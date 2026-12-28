import os

# Don't split test songs into instruments in the background (slow, and the threads outlive the tests).
os.environ["LIGHTSHOW_NO_INSTRUMENTS"] = "1"
