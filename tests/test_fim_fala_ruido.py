import unittest
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from jarvis import escutar
from jarvis.processamento_audio import AnaliseFrame

class Entrada:
    def __init__(self,**kwargs): self.n=0
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def read(self,n):
        self.n+=1
        return np.full((n,1),self.n,dtype=np.int16),False

class Detector:
    ruido_rms=.005
    backend='simulado'
    def processar(self,audio,falando=False):
        a=np.asarray(audio,dtype=np.int16).reshape(-1)
        return AnaliseFrame(a,True,.02,.005,12,True,True)

class FimFalaRuido(unittest.TestCase):
    def test_modo_enter_nao_encerra_por_silencio_antes_da_tecla(self):
        class DetectorComSilencio(Detector):
            def processar(self, audio, falando=False):
                a = np.asarray(audio, dtype=np.int16).reshape(-1)
                ativo = int(a[0]) <= 8
                return AnaliseFrame(a, ativo, .02, .005, 12, ativo, ativo)
        sd = SimpleNamespace(InputStream=Entrada)
        with patch.object(escutar, 'detector_fala', DetectorComSilencio()), \
             patch.object(escutar, '_enter_finalizar', side_effect=[False]*80 + [True]):
            audio = escutar._ler_microfone(sd, True, None, True, 30, fim_manual_obrigatorio=True)
        frames = audio.reshape(-1, escutar.BLOCO)
        self.assertEqual(int(frames[-1, 0]), 81)

    def test_enter_sem_fala_cancela_gravacao(self):
        class Silencio(Detector):
            def processar(self, audio, falando=False):
                a = np.asarray(audio, dtype=np.int16).reshape(-1)
                return AnaliseFrame(a, False, .001, .005, -4, False, False)
        with patch.object(escutar, 'detector_fala', Silencio()), \
             patch.object(escutar, '_enter_finalizar', return_value=True):
            self.assertIsNone(escutar._ler_microfone(SimpleNamespace(InputStream=Entrada), False, None, True, 30, fim_manual_obrigatorio=True))
    def test_enter_encerra_mesmo_com_voz_de_fundo_continua(self):
        sd=SimpleNamespace(InputStream=Entrada)
        with patch.object(escutar,'detector_fala',Detector()), patch.object(escutar,'_enter_finalizar',side_effect=[True]+[False]*8+[True]):
            a=escutar._ler_microfone(sd,False,None,True)
        frames=a.reshape(-1,escutar.BLOCO)
        self.assertEqual(int(frames[0,0]),1)
        self.assertEqual(int(frames[-1,0]),10)

    def test_limite_duracao_encerra_quando_vad_fica_ativo(self):
        sd=SimpleNamespace(InputStream=Entrada)
        with patch.object(escutar,'detector_fala',Detector()):
            a=escutar._ler_microfone(sd,False,None,False,3)
        self.assertLessEqual(len(a),int(3.7*escutar.TAXA))
        self.assertGreaterEqual(len(a),int(3*escutar.TAXA))

    def test_sem_enter_nao_interrompe_pausa_curta(self):
        with patch.object(escutar.sys.stdin,'isatty',return_value=False), patch.object(escutar.select,'select') as selecionar:
            self.assertFalse(escutar._enter_finalizar())
            selecionar.assert_not_called()
