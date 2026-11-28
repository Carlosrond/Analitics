import unittest
from aceite import avaliar, assinatura


class TestAceite(unittest.TestCase):
    def test_documentacao(self):
        self.assertEqual(avaliar([("docs/uso.md", b"M")], ""), (None, []))

    def test_regra_funcional(self):
        itens = [("lib/calculo.py", b"v1")]
        chave, falta = avaliar(itens, "")
        self.assertEqual(len(falta), 1)
        prova = f"Funcional verificado: {chave} | Executar caso de valor zero | Total calculado igual a zero"
        self.assertEqual(avaliar(itens, prova)[1], [])
        self.assertTrue(avaliar(itens, f"<!-- {prova} -->")[1])
        self.assertTrue(avaliar(itens, f"```\n{prova}\n```")[1])
        self.assertTrue(avaliar(itens, f"Funcional verificado: {chave} | <teste> | pendente")[1])

    def test_tela_e_validade(self):
        itens = [("pagina.html", b"v1")]
        chave, faltas = avaliar(itens, "")
        self.assertEqual(len(faltas), 2)
        prova = (f"Funcional verificado: {chave} | Reabrir pedido | Total preservado\n"
                 f"UX conferida: {chave} | Revisora UX | Pedido em 390 px | Total e botão visíveis")
        self.assertEqual(avaliar(itens + [("docs/uso.md", b"M")], prova)[1], [])
        self.assertEqual(len(avaliar([("pagina.html", b"v2")], prova)[1]), 2)

    def test_impacto_indireto_e_exclusao(self):
        itens = [("src/api.ts", b"M")]
        self.assertEqual(len(avaliar(itens, "Impacto visual: sim")[1]), 2)
        self.assertEqual(avaliar([("src/__tests__/tela.tsx", b"M")], "")[1], [])
        self.assertNotEqual(assinatura([("a.ts", b"D")]), assinatura([("b.ts", b"D")]))
