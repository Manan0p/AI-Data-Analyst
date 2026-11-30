from __future__ import annotations

import io
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

import pandas as pd
from app.config import settings
from app.database.connection import SessionLocal
from app.database.models import DatasetModel

logger = logging.getLogger(__name__)


@dataclass
class Dataset:
    id: str
    name: str
    frame: pd.DataFrame
    owner_id: str | None = None


class DatasetRegistry:
    def __init__(self):
        self._cache: dict[str, Dataset] = {}
        self._lock = RLock()
        self.upload_dir: Path = settings.upload_dir
        try:
            self.upload_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            import tempfile
            logger.warning(
                "Could not create upload_dir (%s): %s. Falling back to temp directory.",
                self.upload_dir,
                exc,
            )
            self.upload_dir = Path(tempfile.gettempdir()) / "insightforge" / "uploads"
            try:
                self.upload_dir.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                logger.warning("Could not create temp upload_dir: %s. Operating in memory-only mode.", e)

    def _storage_path(self, storage_key: str) -> Path | None:
        if storage_key.startswith("in-memory://"):
            return None
        candidate = Path(storage_key)
        if candidate.is_absolute() or candidate.exists():
            return candidate
        return (self.upload_dir / candidate).resolve()

    def add(self, dataset: Dataset, owner_id: str | None = None):
        with self._lock:
            effective_owner = owner_id or dataset.owner_id
            if effective_owner is None:
                logger.warning("Adding dataset %s without an owner; authenticated routes will not expose it.", dataset.id)
            dataset.owner_id = effective_owner

            cached = self._cache.get(dataset.id)
            if cached and cached.owner_id != effective_owner:
                raise ValueError(f"Dataset ID collision for '{dataset.id}'")

            # 1. Persist CSV payload to storage volume (if writable) and prepare DB payload
            storage_key = f"in-memory://{dataset.id}"
            csv_text = dataset.frame.to_csv(index=False)
            preview_rows = json.loads(
                json.dumps(
                    dataset.frame.head(10).where(dataset.frame.notna(), None).to_dict(orient="records"),
                    default=str,
                )
            )
            try:
                self.upload_dir.mkdir(parents=True, exist_ok=True)
                csv_path = (self.upload_dir / f"{dataset.id}.csv").resolve()
                csv_path.write_text(csv_text, encoding="utf-8")
                storage_key = str(csv_path)
            except Exception as exc:
                logger.warning("Could not persist CSV file to disk (%s): %s. Keeping in DB/memory.", self.upload_dir, exc)

            # 2. Persist metadata + CSV payload to database
            db = SessionLocal()
            try:
                schema_dict = {str(col): str(dataset.frame[col].dtype) for col in dataset.frame.columns}
                existing = db.query(DatasetModel).filter(DatasetModel.id == dataset.id).first()
                if existing:
                    if existing.owner_id != effective_owner:
                        raise ValueError(f"Dataset ID collision for '{dataset.id}'")
                    existing.owner_id = effective_owner
                    existing.filename = dataset.name
                    existing.storage_key = storage_key
                    existing.row_count = len(dataset.frame)
                    existing.column_schema = schema_dict
                    existing.csv_content = csv_text
                    existing.preview_json = preview_rows
                else:
                    rec = DatasetModel(
                        id=dataset.id,
                        owner_id=effective_owner,
                        filename=dataset.name,
                        storage_key=storage_key,
                        row_count=len(dataset.frame),
                        column_schema=schema_dict,
                        csv_content=csv_text,
                        preview_json=preview_rows,
                    )
                    db.add(rec)
                db.commit()
            except Exception as exc:
                db.rollback()
                logger.warning("Failed to persist dataset metadata to database: %s", exc)
                if isinstance(exc, ValueError) and "collision" in str(exc).lower():
                    raise
            finally:
                db.close()

            self._cache[dataset.id] = dataset

    def get(self, dataset_id: str, owner_id: str | None = None) -> Dataset:
        with self._lock:
            # 1. Check in-memory fast cache
            if dataset_id in self._cache:
                item = self._cache[dataset_id]
                if owner_id is not None and item.owner_id != owner_id:
                    raise KeyError(f"Dataset '{dataset_id}' was not found")
                return item

            # 2. Rehydrate from DB and file storage
            db = SessionLocal()
            try:
                query = db.query(DatasetModel).filter(DatasetModel.id == dataset_id)
                if owner_id is not None:
                    query = query.filter(DatasetModel.owner_id == owner_id)
                rec = query.first()
                if not rec:
                    raise KeyError(f"Dataset '{dataset_id}' was not found")

                storage_path = self._storage_path(rec.storage_key)
                if storage_path is not None and storage_path.exists():
                    frame = pd.read_csv(storage_path)
                elif getattr(rec, "csv_content", None):
                    frame = pd.read_csv(io.StringIO(rec.csv_content))
                elif storage_path is None:
                    raise KeyError(f"Dataset file for '{dataset_id}' is not persisted")
                else:
                    raise KeyError(f"Dataset file for '{dataset_id}' not found on storage")

                item = Dataset(id=rec.id, name=rec.filename, frame=frame, owner_id=rec.owner_id)
                self._cache[rec.id] = item
                return item
            finally:
                db.close()

    def delete(self, dataset_id: str, owner_id: str | None = None) -> bool:
        with self._lock:
            db = SessionLocal()
            found = False
            try:
                query = db.query(DatasetModel).filter(DatasetModel.id == dataset_id)
                if owner_id is not None:
                    query = query.filter(DatasetModel.owner_id == owner_id)
                rec = query.first()
                if rec:
                    found = True
                    storage_path = self._storage_path(rec.storage_key)
                    if storage_path and storage_path.exists():
                        try:
                            storage_path.unlink()
                        except Exception:
                            pass
                    db.delete(rec)
                    db.commit()
            except Exception as exc:
                db.rollback()
                logger.warning("Error deleting dataset from DB: %s", exc)
            finally:
                db.close()

            if dataset_id in self._cache:
                item = self._cache[dataset_id]
                if owner_id is not None and item.owner_id != owner_id:
                    return False
                del self._cache[dataset_id]
                found = True

            return found

    def list(self, owner_id: str | None = None) -> list[Dataset]:
        with self._lock:
            db = SessionLocal()
            datasets: list[Dataset] = []
            try:
                query = db.query(DatasetModel)
                if owner_id is not None:
                    query = query.filter(DatasetModel.owner_id == owner_id)
                records = query.all()
                for rec in records:
                    if rec.id in self._cache:
                        datasets.append(self._cache[rec.id])
                    else:
                        storage_path = self._storage_path(rec.storage_key)
                        if storage_path and storage_path.exists():
                            frame = pd.read_csv(storage_path)
                            ds = Dataset(id=rec.id, name=rec.filename, frame=frame, owner_id=rec.owner_id)
                            self._cache[rec.id] = ds
                            datasets.append(ds)
                        elif getattr(rec, "csv_content", None):
                            frame = pd.read_csv(io.StringIO(rec.csv_content))
                            ds = Dataset(id=rec.id, name=rec.filename, frame=frame, owner_id=rec.owner_id)
                            self._cache[rec.id] = ds
                            datasets.append(ds)
                return datasets
            except Exception as exc:
                logger.warning("Failed to list datasets from DB; falling back to cache: %s", exc)
                if owner_id is not None:
                    return [d for d in self._cache.values() if d.owner_id == owner_id]
                return list(self._cache.values())
            finally:
                db.close()

    def list_summaries(self, owner_id: str | None = None) -> list[dict]:
        """Return lightweight dataset summaries from DB metadata without loading full CSVs."""
        with self._lock:
            db = SessionLocal()
            try:
                query = db.query(DatasetModel)
                if owner_id is not None:
                    query = query.filter(DatasetModel.owner_id == owner_id)
                records = query.all()
                summaries: list[dict] = []
                for rec in records:
                    if rec.id in self._cache:
                        d = self._cache[rec.id]
                        summaries.append({
                            "id": d.id,
                            "name": d.name,
                            "rows": len(d.frame),
                            "columns": len(d.frame.columns),
                            "preview": d.frame.head(10).where(d.frame.notna(), None).to_dict(orient="records"),
                        })
                    else:
                        col_count = len(rec.column_schema) if isinstance(rec.column_schema, dict) else 0
                        preview = rec.preview_json if isinstance(rec.preview_json, list) else []
                        summaries.append({
                            "id": rec.id,
                            "name": rec.filename,
                            "rows": int(rec.row_count or 0),
                            "columns": col_count,
                            "preview": preview,
                        })
                return summaries
            except Exception as exc:
                logger.warning("Failed to list dataset summaries from DB; falling back to full list: %s", exc)
                return [
                    {
                        "id": d.id,
                        "name": d.name,
                        "rows": len(d.frame),
                        "columns": len(d.frame.columns),
                        "preview": d.frame.head(10).where(d.frame.notna(), None).to_dict(orient="records"),
                    }
                    for d in self.list(owner_id=owner_id)
                ]
            finally:
                db.close()

    def clear(self, owner_id: str | None = None) -> None:
        """Clear datasets for owner or entire registry."""
        with self._lock:
            db = SessionLocal()
            try:
                query = db.query(DatasetModel)
                if owner_id is not None:
                    query = query.filter(DatasetModel.owner_id == owner_id)
                recs = query.all()
                for rec in recs:
                    storage_path = self._storage_path(rec.storage_key)
                    if storage_path and storage_path.exists():
                        try:
                            storage_path.unlink()
                        except Exception:
                            pass
                    db.delete(rec)
                db.commit()
            except Exception as exc:
                db.rollback()
                logger.warning("Failed to clear datasets from DB: %s", exc)
            finally:
                db.close()

            if owner_id is not None:
                to_delete = [k for k, v in self._cache.items() if v.owner_id == owner_id]
                for k in to_delete:
                    del self._cache[k]
            else:
                self._cache.clear()

    @staticmethod
    def table_name(dataset_id: str) -> str:
        return "dataset_" + re.sub(r"[^a-zA-Z0-9_]", "_", dataset_id)


registry = DatasetRegistry()
