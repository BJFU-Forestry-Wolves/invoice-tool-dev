from platform_app.cli import main

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
