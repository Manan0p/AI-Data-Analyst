import pytest
from app.memory.session import ConversationMemory


def test_analytical_query_cache_in_memory_behavior():
    mem = ConversationMemory()
    dataset_id = "test_ds_cache"
    query = "What is the total revenue by region?"
    sample_result = {
        "answer": "Total revenue is $500,000 across 4 regions.",
        "reasoning": "Aggregated sum by region.",
        "confidence": 0.95,
        "generated_sql": "SELECT region, SUM(revenue) FROM dataset_test GROUP BY region",
        "chart": None,
    }

    # When Redis is not configured, get_query_cache should safely return None without throwing
    res = mem.get_query_cache(dataset_id, query)
    assert res is None

    # Setting query cache should safely no-op without errors
    mem.set_query_cache(dataset_id, query, sample_result)


def test_profile_cache_in_memory_behavior():
    mem = ConversationMemory()
    dataset_id = "test_ds_profile"
    sample_profile = {
        "dataset_id": dataset_id,
        "rows": 100,
        "columns": 5,
        "column_types": {"sales": "float64"},
    }

    res = mem.get_profile_cache(dataset_id)
    assert res is None

    # Setting profile cache should safely no-op without errors
    mem.set_profile_cache(dataset_id, sample_profile)


def test_vector_relevant_query_without_client():
    mem = ConversationMemory()
    # When vector client is not connected, get_relevant safely returns empty list
    results = mem.get_relevant("sess_123", "Any query", owner_id="user_1")
    assert results == []
