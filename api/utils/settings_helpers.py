from backend.utils.encryption import encrypt_secret


def _merge_settings(existing: dict, incoming: dict) -> dict:
    """Deep-merge an incoming settings dict over an existing one, handling the
    ``local_llm_config.api_key`` placeholder semantics: the masked literal
    ``"•••"`` keeps the stored key, a real key is encrypted before storing, and
    an empty/absent key removes it."""
    merged = {**existing, **incoming}

    llm_in = incoming.get("local_llm_config")
    if isinstance(llm_in, dict):
        llm_merged = dict(merged.get("local_llm_config") or {})
        in_key = llm_in.get("api_key")
        if in_key == "•••":
            stored_key = (existing.get("local_llm_config") or {}).get("api_key")
            if stored_key:
                llm_merged["api_key"] = stored_key
            else:
                llm_merged.pop("api_key", None)
        elif in_key:
            llm_merged["api_key"] = encrypt_secret(in_key)
        else:
            llm_merged.pop("api_key", None)
        merged["local_llm_config"] = llm_merged

    return merged
