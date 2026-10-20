from io import BytesIO
import unittest

import pandas as pd

from sentinel.analysis import AnalysisError
from sentinel.sources import read_upload


class SourceTests(unittest.TestCase):
    def test_reads_csv(self):
        frame = read_upload("orders.csv", b"id,total\n1,20\n")
        self.assertEqual(frame.to_dict(orient="records"), [{"id": 1, "total": 20}])

    def test_rejects_unsupported_file_type(self):
        with self.assertRaisesRegex(AnalysisError, "Legacy .xls"):
            read_upload("orders.xls", b"not an Excel workbook")

    def test_reads_selected_excel_sheet(self):
        workbook = BytesIO()
        with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
            pd.DataFrame({"id": [1]}).to_excel(writer, sheet_name="first", index=False)
            pd.DataFrame({"id": [2]}).to_excel(writer, sheet_name="second", index=False)
        frame = read_upload("orders.xlsx", workbook.getvalue(), sheet_name="second")
        self.assertEqual(frame["id"].tolist(), [2])

    def test_rejects_malformed_excel(self):
        with self.assertRaisesRegex(AnalysisError, "Could not read"):
            read_upload("bad.xlsx", b"not an Excel workbook")


if __name__ == "__main__":
    unittest.main()
