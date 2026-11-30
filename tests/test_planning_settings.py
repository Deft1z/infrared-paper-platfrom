import json

from infrared_extraction.llm import factory


def test_planning_settings_resolve_both_generations_of_profile_and_environment_keys(tmp_path, monkeypatch):
    profile = tmp_path / "custom.json"
    settings = {"model": "domain", "base_url": "https://example.invalid", "max_tokens": 500,
                "paper_map_model": "legacy-profile", "paper_map_max_tokens": 700}
    profile.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("CUSTOM_PROFILE_FILE", str(profile))
    monkeypatch.setenv("CUSTOM_API_KEY", "test")
    for prefix in ("CUSTOM_", "CUSTOM_PLANNING_", "CUSTOM_PAPER_MAP_"):
        for field in ("MODEL", "MAX_TOKENS"):
            monkeypatch.delenv(prefix + field, raising=False)
    monkeypatch.setattr(factory, "OpenAICompatibleProvider", lambda **kwargs: kwargs)

    def build(purpose):
        return factory.build_live_provider("custom", purpose=purpose, cache_dir=tmp_path)

    assert build("planning")["model"] == "legacy-profile"
    assert build("planning")["max_tokens"] == 700
    settings.update(planning_model="current-profile", planning_max_tokens=800)
    profile.write_text(json.dumps(settings), encoding="utf-8")
    assert build("planning")["model"] == "current-profile"
    assert build("planning")["max_tokens"] == 800
    monkeypatch.setenv("CUSTOM_PAPER_MAP_MODEL", "legacy-env")
    assert build("planning")["model"] == "legacy-env"
    monkeypatch.setenv("CUSTOM_PLANNING_MODEL", "current-env")
    assert build("planning")["model"] == build("paper_map")["model"] == "current-env"
    assert build("planning")["cache_dir"] == tmp_path / "custom" / "paper_map"
    assert build("extract")["model"] == "domain"
    assert build("extract")["max_tokens"] == 500
