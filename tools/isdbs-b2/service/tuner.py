"""Compatibility entry point. New clients should use 'from yurituner import Tuner'."""
from yurituner.client import Tuner, main, write_channels

if __name__ == "__main__":
    main()
