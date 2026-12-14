import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import flip_rx


def _t(bill, folio, fid, nombres=""):
    return {"bill": bill, "folio": folio, "fiscalid": fid, "nombres": flip_rx.normalizar(nombres)}


class BusquedaParcial(unittest.TestCase):
    def setUp(self):
        self.txs = [_t("54577", "9001", "001-011-000054577", "Maria Perez"),
                    _t("54578", "9002", "001-011-000054578", "Juan Lopez")]

    def test_exacta_gana(self):
        self.assertEqual(len(flip_rx.buscar(self.txs, cualquiera="54577")), 1)

    def test_parcial_cualquiera(self):
        self.assertEqual(len(flip_rx.buscar(self.txs, cualquiera="5457")), 2)
        self.assertEqual(len(flip_rx.buscar(self.txs, cualquiera="9002")), 1)

    def test_parcial_fiscalid_y_bill(self):
        self.assertEqual(len(flip_rx.buscar(self.txs, fiscalid="000054578")), 1)
        self.assertEqual(len(flip_rx.buscar(self.txs, bill="4578")), 1)

    def test_sin_coincidencia(self):
        self.assertEqual(flip_rx.buscar(self.txs, cualquiera="zzzz1"), [])


if __name__ == "__main__":
    unittest.main()
