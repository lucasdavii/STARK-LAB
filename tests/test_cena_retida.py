import unittest
from jarvis.simulador_capacete import CenaRetida

class CanvasFalso:
    def __init__(self):
        self.chamadas=[]; self.proximo=0
    def __getattr__(self, nome):
        def chamada(*args, **kw):
            self.chamadas.append((nome, args, kw))
            if nome.startswith('create_'):
                self.proximo += 1
                return self.proximo
        return chamada

class TestCenaRetida(unittest.TestCase):
    def test_reaproveita_itens_sem_limpar_e_atualiza_so_movimento(self):
        c=CanvasFalso(); cena=CenaRetida(c)
        cena.iniciar(); cena.create_rectangle(0,0,10,10,fill='black'); cena.create_arc(1,1,8,8,start=1); cena.finalizar()
        c.chamadas.clear()
        cena.iniciar(); cena.create_rectangle(0,0,10,10,fill='black'); cena.create_arc(1,1,8,8,start=2); cena.finalizar()
        self.assertEqual([a[0] for a in c.chamadas],['itemconfigure'])
    def test_mudanca_de_tela_remove_sobras_e_mantem_ordem(self):
        c=CanvasFalso(); cena=CenaRetida(c)
        cena.iniciar(); cena.create_text(1,1,text='A'); cena.create_line(1,1,2,2); cena.finalizar()
        c.chamadas.clear(); cena.iniciar(); cena.create_rectangle(0,0,1,1); cena.finalizar()
        self.assertEqual([a[0] for a in c.chamadas],['delete','create_rectangle','delete','tag_raise'])

if __name__ == '__main__': unittest.main()
