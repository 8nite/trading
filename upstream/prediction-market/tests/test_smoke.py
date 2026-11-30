def test_repo_imports():
    import importlib
    for mod in ["polymarket_fetcher.client", "polymarket_fetcher.resilience"]:
        importlib.import_module(mod)
