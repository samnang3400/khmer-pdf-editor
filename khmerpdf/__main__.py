if __name__ == "__main__":  # not again in the page helpers (helpers.py), which import this module
    import multiprocessing
    multiprocessing.freeze_support()
    from .app import main
    main()
