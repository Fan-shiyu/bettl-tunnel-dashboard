"""Prove the three-section append against the pre-F1 Git version."""
from pathlib import Path
import subprocess
root=Path(__file__).resolve().parents[2]
previous=subprocess.check_output(['git','show','fca1e61^:AGENTS.md'],cwd=root).decode('utf-8').rstrip()
current=(root/'AGENTS.md').read_text(encoding='utf-8')
assert current.startswith(previous+'\n\n')
appended=current[len(previous):].strip()
assert appended.count('\n## ')+int(appended.startswith('## '))==3
(root/'foundation_output/reports/guidance_append.md').write_text(appended+'\n',encoding='utf-8')
print('Three appended sections; preceding content preserved.')
