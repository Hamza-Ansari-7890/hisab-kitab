import copy
import threading
import time


DEFAULT_TTL_SECONDS = 45

_lock = threading.RLock()
_entries = {}
_global_generation = 0
_key_generations = {}
_user_generations = {}
_group_generations = {}
_personal_user_generations = {}
_personal_month_generations = {}


def _purge_expired(now):
    for key, (expires_at, _) in list(_entries.items()):
        if expires_at <= now:
            _entries.pop(key, None)


def _cache_scope(key):
    parts = key.split(":")
    if len(parts) == 2 and parts[0] == "homepage_summary":
        return "user", parts[1], None
    if len(parts) == 2 and parts[0] in (
        "udhari_summary",
        "udhari_log",
        "vasooli_breakdown",
        "notification_summary",
    ):
        return "user", parts[1], None
    if len(parts) == 3 and parts[0] == "notification_feed":
        return "user", parts[1], None
    if len(parts) == 3 and parts[0] == "group_detail":
        return "user_group", parts[2], parts[1]
    if len(parts) == 3 and parts[0] in (
        "personal_expense_summary",
        "personal_expense_log",
    ):
        return "personal_expense", parts[1], parts[2]
    return None, None, None


def _version(key):
    scope, user_id, scoped_id = _cache_scope(key)
    return (
        _global_generation,
        _key_generations.get(key, 0),
        _user_generations.get(user_id, 0) if scope in ("user", "user_group") else 0,
        _group_generations.get(scoped_id, 0) if scope == "user_group" else 0,
        _personal_user_generations.get(user_id, 0)
        if scope == "personal_expense"
        else 0,
        _personal_month_generations.get((user_id, scoped_id), 0)
        if scope == "personal_expense"
        else 0,
    )


def get_cache_version(key):
    with _lock:
        return _version(key)


def get_cache(key):
    now = time.monotonic()
    with _lock:
        _purge_expired(now)
        entry = _entries.get(key)
        if entry is None:
            return None
        _, value = entry
        return copy.deepcopy(value)


def set_cache(key, value, ttl=DEFAULT_TTL_SECONDS, expected_version=None):
    if ttl <= 0:
        raise ValueError("Cache TTL must be greater than zero.")
    with _lock:
        _purge_expired(time.monotonic())
        if expected_version is not None and _version(key) != expected_version:
            return False
        _entries[key] = (time.monotonic() + ttl, copy.deepcopy(value))
        return True


def invalidate_user_cache(user_id):
    user_id = str(user_id)
    with _lock:
        _user_generations[user_id] = _user_generations.get(user_id, 0) + 1
        for key in list(_entries):
            scope, key_user_id, _ = _cache_scope(key)
            if scope == "user" and key_user_id == user_id:
                _entries.pop(key, None)
            elif scope == "user_group" and key_user_id == user_id:
                _entries.pop(key, None)


def invalidate_udhari_cache(user_id):
    invalidate_user_cache(user_id)


def invalidate_group_cache(group_id):
    group_id = str(group_id)
    with _lock:
        _group_generations[group_id] = _group_generations.get(group_id, 0) + 1
        for key in list(_entries):
            scope, _, key_group_id = _cache_scope(key)
            if scope == "user_group" and key_group_id == group_id:
                _entries.pop(key, None)


def invalidate_personal_expense_cache(user_id, month_year=None):
    user_id = str(user_id)
    month_year = str(month_year) if month_year is not None else None
    with _lock:
        if month_year is not None:
            scope_key = (user_id, month_year)
            _personal_month_generations[scope_key] = (
                _personal_month_generations.get(scope_key, 0) + 1
            )
        else:
            _personal_user_generations[user_id] = (
                _personal_user_generations.get(user_id, 0) + 1
            )
        for key in list(_entries):
            scope, key_user_id, key_month_year = _cache_scope(key)
            if (
                scope == "personal_expense"
                and key_user_id == user_id
                and (month_year is None or key_month_year == month_year)
            ):
                _entries.pop(key, None)


def clear_all_cache():
    global _global_generation
    with _lock:
        _entries.clear()
        _global_generation += 1
        _key_generations.clear()
        _user_generations.clear()
        _group_generations.clear()
        _personal_user_generations.clear()
        _personal_month_generations.clear()
