"""The data files of the React site, one module per page.

Everything is calculated here with the functions the Streamlit pages use. Those
modules import each other as top-level names, so their folder goes on the path.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))
