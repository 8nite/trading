"""Allow `python -m research --refresh` etc. — delegates to research.cli."""

from research.cli import main

if __name__ == "__main__":
    main()
