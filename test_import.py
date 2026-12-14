"""Quick import check. Run: python test_import.py"""
import sys
from pathlib import Path

# Add the boosted folder so relative imports resolve
sys.path.insert(0, str(Path(__file__).parent))

from assistant import Assistant
print("Import successful — Assistant loaded")
