"""Controllo automatico delle sintesi (controlli.py)."""
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import controlli  # noqa: E402
import newsletter_pocus as nl  # noqa: E402

ABSTRACT = ("Twelve studies with 12,450 patients. Sensitivity was 0.91 (95% CI 0.748,0.803); "
            "eighty-seven operators; E/e' ratio above 14; n=1\u2009234.")
TESTO = "parola " * 100


def art(sintesi=TESTO, **k):
    return {"pmid": "1", "titolo": "T", "abstract": ABSTRACT, "sintesi_it": sintesi, **k}


class Numeri(unittest.TestCase):
    def test_presenti_in_ogni_forma(self):
        self.assertEqual(controlli.controlla_sintesi(art(
            TESTO + "12 studi, 12.450 pazienti, 0,91 (IC 95% 0.748-0.803), 87 operatori, 1234")), [])

    def test_inventato_segnalato(self):
        for testo, atteso in (("0.93", "0.93"), ("0,93", "0.93"), ("450", "450")):
            with self.subTest(testo):
                self.assertEqual(controlli.controlla_sintesi(art(TESTO + testo)),
                                 [f"numeri non presenti nell'abstract: {atteso}"])


class Lingua(unittest.TestCase):
    def test_ecografia_e_citazioni_non_sono_errori(self):
        for frase in ("rapporto E/e' elevato", "rapporto E/e’ > 14", "e' settale ridotta",
                      "un po' di versamento", "il segno 'sliding lung' assente", "le evidenze"):
            with self.subTest(frase):
                self.assertEqual(controlli.controlla_sintesi(art(TESTO + frase)), [])

    def test_errori_segnalati(self):
        for frase in ("la qualita' migliora", "l'esame e' utile", "la sensibilita resta alta",
                      "quadro severo", "differenza significativa", "eseguita MRI"):
            with self.subTest(frase):
                self.assertEqual(len(controlli.controlla_sintesi(art(TESTO + frase))), 1)

    def test_lunghezze(self):
        self.assertEqual(len(controlli.controlla_sintesi(
            art("breve", rilevanza="a " * 31, limite="a " * 26))), 3)

    def test_tolleranza_sulle_parole(self):
        for n, segnalata in ((84, True), (85, False), (89, False), (125, False), (126, True)):
            with self.subTest(n):
                self.assertEqual(bool(controlli.controlla_sintesi(art("parola " * n))), segnalata)

    def test_senza_abstract_basta_una_frase(self):
        self.assertEqual(controlli.controlla_sintesi(art("Abstract assente.", abstract="")), [])


class Pipeline(unittest.TestCase):
    def test_segnala_ma_non_toglie_ne_modifica(self):
        articoli = [art(), art("breve")]
        with self.assertLogs(nl.log, "WARNING") as registro:
            self.assertEqual(len(nl.registra_controlli(articoli)), 2)
        self.assertEqual([len(a["lint"]) for a in articoli], [0, 1])
        self.assertEqual(articoli[1]["sintesi_it"], "breve")
        import avviso
        self.assertFalse(any(avviso.WARNING_GRAVE.search(r) for r in registro.output))

    def test_un_errore_del_controllo_non_ferma_la_newsletter(self):
        with mock.patch.object(controlli, "controlla_sintesi", side_effect=ValueError("x")):
            self.assertEqual(len(nl.registra_controlli([art()])), 1)


if __name__ == "__main__":
    unittest.main()
