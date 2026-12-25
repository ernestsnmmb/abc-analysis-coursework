import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from abc_logic import calculate_abc

def rows(values):
    return [{"sku":f"SKU-{i:03d}","name":f"Товар {i}","revenue_cents":v} for i,v in enumerate(values,1)]

class ABCTests(unittest.TestCase):
    def test_80_15_5(self):
        result,total=calculate_abc(rows([80,15,5]))
        self.assertEqual([x["group"] for x in result],["A","B","C"])
        self.assertEqual([x["cumulative"] for x in result],["80,00","95,00","100,00"])
    def test_threshold_crossing(self):
        result,total=calculate_abc(rows([70,20,10]))
        self.assertEqual([x["group"] for x in result],["A","A","B"])
    def test_zero_total(self):
        result,total=calculate_abc(rows([0,0]))
        self.assertEqual(result,[])
        self.assertEqual(total,0)
    def test_zero_revenue_is_c(self):
        result,total=calculate_abc(rows([100,0]))
        self.assertEqual([x["group"] for x in result],["A","C"])
    def test_tie_sorted_by_sku(self):
        data=[{"sku":"B","name":"B","revenue_cents":100},{"sku":"A","name":"A","revenue_cents":100}]
        result,total=calculate_abc(data)
        self.assertEqual([x["sku"] for x in result],["A","B"])

if __name__ == "__main__":
    unittest.main()
