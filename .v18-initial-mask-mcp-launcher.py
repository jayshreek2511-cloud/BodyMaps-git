import os
import runpy
import sys
import tomllib
from pathlib import Path

config = Path(r"C:\Users\PC-019\.codex\config.toml")
with config.open("rb") as stream:
    connection = tomllib.load(stream)["mcp_servers"]["nninteractive"]
os.environ["NN_INTERACTIVE_API_KEY"] = connection["env"]["NN_INTERACTIVE_API_KEY"]

extension = Path(r"D:\PanTS_P1_AutoCorrections_v18_ControlValidation\initial_mask_mcp_extension.py")
sys.argv[0] = str(extension)
runpy.run_path(str(extension), run_name="__main__")
