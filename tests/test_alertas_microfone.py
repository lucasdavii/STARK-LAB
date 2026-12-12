import contextlib,io,unittest
from unittest.mock import patch
import numpy as np
from jarvis import escutar

class Stream:
    def __init__(self,v): self.valor=v
    def read(self,n): return np.full((n,1),self.valor,dtype=np.int16),False
class Detector:
    def __init__(self,valor): self.valor=valor
    def calibrar(self,frames): return self.valor
class TestAlertas(unittest.TestCase):
    def test_calibracao_ruidosa_e_saturacao_sao_distintas(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out): escutar.calibrar_microfone(Stream(1000),Detector(.3273))
        self.assertIn('ruído muito alto',out.getvalue())
        self.assertNotIn('saturada na calibração',out.getvalue())
        out=io.StringIO()
        with contextlib.redirect_stdout(out): escutar.calibrar_microfone(Stream(32767),Detector(.15))
        self.assertIn('saturada na calibração',out.getvalue())
    def test_informa_provedor_efetivo_sem_audio_real(self):
        class Motor:
            ativo='groq'
            def transcrever(self,*args,**kw):return {'alternative':[{'transcript':'olá'}]}
        out=io.StringIO()
        with patch.object(escutar,'capturar_audio',return_value=np.zeros(960,dtype=np.int16)),contextlib.redirect_stdout(out):
            escutar.escutar(alternativas=True,motor_stt=Motor())
        self.assertIn('provedor: groq',out.getvalue())
