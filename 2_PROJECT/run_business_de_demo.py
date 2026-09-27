from pathlib import Path
import sys, json
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'engineering/python'))
from medallion_pipeline import run
result=run()
print(json.dumps(result,indent=2))
