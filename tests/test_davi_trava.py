import os, subprocess, sys, tempfile, unittest
from pathlib import Path

class TestDaviTrava(unittest.TestCase):
    def test_comando_antigo_piper_nao_troca_voz_em_modo_exclusivo(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            env=os.environ.copy()
            env.update(JARVIS_SOMENTE_DAVI='true',ELEVENLABS_API_KEY='',ELEVENLABS_VOICE_DAVI='',
                       ELEVENLABS_ALLOW_PAID='false',GROQ_API_KEY='',ELEVENLABS_STATE_DIR=temp,
                       PYTHONDONTWRITEBYTECODE='1')
            p=subprocess.run([sys.executable,'jarvis/main.py','--texto','--voz','--offline',
                              '--sem-memoria-persistente','--tts-engine','piper'],
                cwd=root,env=env,input='bom dia\nencerrar sistema\n',text=True,capture_output=True,timeout=20)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn('Modo Davi exclusivo',p.stdout)
            self.assertIn('Síntese de voz ativada: elevenlabs/davi',p.stdout)
            self.assertNotIn('Síntese de voz ativada: piper/',p.stdout)
            self.assertIn('Davi indisponível',p.stdout)
