import sys

if "--install" in sys.argv[1:]:
    from .launcher import install

    install()
else:
    from .app import main

    main()
