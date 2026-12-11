import os
import sys

# Make `dealer_inquiry` and `fixture_server` importable when running `pytest` from the repo root.
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
