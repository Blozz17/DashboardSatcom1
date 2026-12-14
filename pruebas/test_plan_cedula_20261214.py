import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import flip_rx


class PlanConCedula(unittest.TestCase):
    def test_columnas(self):
        f, e = flip_rx.leer_plan("118756\tFE116984\t1012345678\t13\t263161293395324555\n118944 - 900123456 31\n118950 FE117000")
        self.assertEqual(e, [])
        self.assertEqual((f[0]["consecutivo"], f[0]["cedula"], f[0]["tipo_id"], f[0]["id_req"]),
                         ("116984", "1012345678", "13", "263161293395324555"))
        self.assertEqual((f[1]["consecutivo"], f[1]["cedula"], f[1]["tipo_id"]), ("", "900123456", "31"))
        self.assertEqual((f[2]["cedula"], f[2]["tipo_id"], f[2]["nombre"]), ("", "", ""))

    def test_nombre(self):
        f, _ = flip_rx.leer_plan("1 FE5 123 13 Hotel Sol SAS\n2 FE6 123 Ana Maria")
        self.assertEqual((f[0]["tipo_id"], f[0]["nombre"]), ("13", "Hotel Sol SAS"))
        self.assertEqual((f[1]["tipo_id"], f[1]["nombre"]), ("", "Ana Maria"))


if __name__ == "__main__":
    unittest.main()
