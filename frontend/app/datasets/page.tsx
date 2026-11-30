'use client';

import Link from 'next/link';
import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/services/api';
import { UploadPanel } from '@/components/UploadPanel';
import { useAuth } from '@/store/useAuth';

export default function DatasetsPage() {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [actionError, setActionError] = useState('');
  const { data: datasets, isLoading } = useQuery({ queryKey: ['datasets', user?.id], queryFn: api.datasets, enabled: !!user });

  async function handleDelete(id: string) {
    setActionError('');
    try {
      await api.deleteDataset(id);
      queryClient.invalidateQueries({ queryKey: ['datasets'] });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'Failed to delete dataset');
    }
  }

  async function handleClearAll() {
    setActionError('');
    try {
      await api.deleteAllDatasets();
      queryClient.invalidateQueries({ queryKey: ['datasets'] });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'Failed to clear datasets');
    }
  }

  return (
    <div className="page-enter max-w-[1400px] mx-auto px-gutter-canvas py-space-lg">
      {/* Header */}
      <div className="mb-8">
        <p className="font-label-sm uppercase tracking-wider text-primary font-semibold mb-1">Manage</p>
        <h1 className="text-3xl font-bold text-on-surface">Datasets</h1>
        <p className="text-on-surface-variant mt-1">Upload and manage your CSV datasets for analysis.</p>
      </div>

      {actionError && (
        <div className="mb-6 rounded-xl bg-error-container/40 border border-error/30 p-space-md text-error text-body-sm font-medium flex items-center justify-between">
          <span>{actionError}</span>
          <button onClick={() => setActionError('')} className="text-xs underline ml-4">Dismiss</button>
        </div>
      )}

      {/* Upload */}
      <div className="mb-10">
        <h2 className="mb-4 text-sm font-semibold text-on-surface">Upload New Dataset</h2>
        <UploadPanel />
      </div>

      {/* List */}
      <div>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-on-surface flex items-center gap-2">
            Uploaded Datasets
            {datasets && (
              <span className="px-2 py-0.5 rounded-full bg-primary-fixed text-on-primary-fixed text-xs font-semibold">{datasets.length}</span>
            )}
          </h2>
          {datasets && datasets.length > 0 && (
            <button
              onClick={handleClearAll}
              className="text-xs text-error hover:bg-error-container/30 px-3 py-1.5 rounded-lg border border-error/30 transition-all font-medium"
            >
              Clear All
            </button>
          )}
        </div>

        {isLoading && (
          <div className="space-y-3 animate-pulse">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-14 rounded-xl bg-surface-container-low border border-outline-variant/20" />
            ))}
          </div>
        )}

        {!isLoading && (!datasets || datasets.length === 0) && (
          <div className="card py-12 text-center">
            <p className="text-3xl mb-3 opacity-30">◈</p>
            <p className="muted">No datasets uploaded yet.</p>
          </div>
        )}

        {datasets && datasets.length > 0 && (
          <div className="rounded-2xl overflow-hidden" style={{ border: '1px solid var(--border)' }}>
            <table className="w-full data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Rows</th>
                  <th>Columns</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {datasets.map(d => (
                  <tr key={d.id}>
                    <td>
                      <div className="flex items-center gap-2.5">
                        <div className="flex h-7 w-7 items-center justify-center rounded-lg flex-shrink-0" style={{ background: 'rgba(34,211,238,0.08)' }}>
                          <span className="text-xs" style={{ color: 'var(--accent-cyan)' }}>◈</span>
                        </div>
                        <span className="font-medium text-white">{d.name}</span>
                      </div>
                    </td>
                    <td className="muted">{d.rows.toLocaleString()}</td>
                    <td className="muted">{d.columns}</td>
                    <td>
                      <div className="flex items-center gap-2">
                        <Link href={`/analyse/${d.id}`} className="btn py-1.5 px-3 text-xs">
                          Analyse
                        </Link>
                        <Link href={`/explore/${d.id}`} className="btn-ghost border rounded-lg py-1.5 px-3 text-xs" style={{ borderColor: 'var(--border)' }}>
                          Explore
                        </Link>
                        <button
                          onClick={() => handleDelete(d.id)}
                          title="Delete dataset"
                          className="text-xs text-rose-400 hover:text-rose-300 p-1.5 rounded-lg hover:bg-rose-950/40 transition-all ml-2"
                        >
                          ✕
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
