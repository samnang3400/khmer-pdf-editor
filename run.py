"""Entry point (used by PyInstaller and for `python run.py`)."""

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()  # the page helpers (helpers.py) start this program again: let them
    from khmerpdf.app import main
    main()
