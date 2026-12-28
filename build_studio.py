"""Run with an output root. Publish only a self-tested Windows bundle."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess,sys,os
base=Path(sys.argv[1]).resolve()
os.chdir(Path(__file__).resolve().parent)
for sub in ['work','outputs']:
 (base/sub).mkdir(exist_ok=True,parents=True)
preset=Path.home()/'.codex/chart-presets'
shared=all((preset/n).is_file() for n in ('matplotlib_style.py','electrodesk.json'))
with TemporaryDirectory(dir=base/'work') as t:
 cmd=[sys.executable,'-X','utf8','-m','PyInstaller','--noconfirm','--log-level','ERROR','--onefile','--windowed','--name','VoltLab','--workpath',t+'/build','--specpath',t,'--distpath',t+'/out']
 if shared:
  cmd+=['--paths',str(preset),'--add-data',str(preset/'electrodesk.json')+';.']
 for backend in ['svg','pdf','agg']:
  cmd+=['--hidden-import','matplotlib.backends.backend_'+backend]
 for path in [Path.cwd()/'index.html',*sorted(Path.cwd().glob('*.css')),*sorted(Path.cwd().glob('*.js'))]:
  cmd+=['--add-data',str(path)+';.']
 for mod in 'PyQt5 pandas IPython pytest tkinter torch sympy jupyter notebook skimage sklearn'.split():
  cmd+=['--exclude-module',mod]
 subprocess.run(cmd+['app.py'],check=True)
 subprocess.run([str(Path(t)/'out/VoltLab.exe'),'--check-renderers'],check=True,timeout=120)
 os.replace(Path(t)/'out/VoltLab.exe',base/'outputs/VoltLab Studio 0.10.exe')
