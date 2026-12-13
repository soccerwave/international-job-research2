import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from scripts.run_local_daily import segment_budget
from src.runtime.local_collection_progress import Progress
from src.sources.shared.euraxess_local import collect_filtered
from src.sources.shared import euraxess as eu

class BudgetTests(unittest.TestCase):
    def test_budget(self):
        remaining = 20
        for _ in range(2):
            cap, used = segment_budget(remaining)
            self.assertEqual((cap,used),(8,10))
            remaining -= used
        self.assertEqual(segment_budget(remaining),(0,0))
        self.assertEqual(segment_budget(3),(1,3))
        self.assertEqual(segment_budget(20,2),(2,4))
    def test_fairness(self):
        with tempfile.TemporaryDirectory() as td:
            p = Progress(Path(td)/"p.json")
            p.attempted("FR")
            self.assertEqual(p.ordered_due(["FR","DE","ES"]),["DE","ES","FR"])

class PaginationTests(unittest.TestCase):
    def test_cursor_and_resumed_tail(self):
        first = eu.SEARCH_URL
        second = first + "?page=1"
        page = SimpleNamespace(url=first,content=lambda: "<html></html>")
        item = {"id":"123","title":"Researcher","url":"https://euraxess.ec.europa.eu/jobs/123","context":"","listing_country_name":"Spain"}
        with tempfile.TemporaryDirectory() as td:
            cursor = Path(td)/"cursor.json"
            with patch.object(eu,"discover_country_facets",return_value={}), patch.object(eu,"_facet_for_code",return_value="job_country:788"), patch.object(eu,"discover_offer_type_facet",return_value="offer_type:job_offer"), patch.object(eu,"_selected_option_values",side_effect=lambda html,name: {"788"} if name=="job_country[]" else {"job_offer"}), patch.object(eu,"parse_listing",return_value=[item]), patch("src.sources.shared.euraxess_local.next_filtered_page",return_value=second):
                records,diag = collect_filtered(page,country_code="ES",max_pages=1,checkpoint=cursor)
                self.assertEqual(len(records),1)
                self.assertEqual(diag["stop_reason"],"configured_page_limit")
                self.assertFalse(diag["listing_complete"])
                self.assertEqual(json.loads(cursor.read_text())["next_url"],second)
            page.url = second
            with patch.object(eu,"discover_country_facets",return_value={}), patch.object(eu,"_facet_for_code",return_value="job_country:788"), patch.object(eu,"discover_offer_type_facet",return_value="offer_type:job_offer"), patch.object(eu,"_selected_option_values",side_effect=lambda html,name: {"788"} if name=="job_country[]" else {"job_offer"}), patch.object(eu,"parse_listing",return_value=[item]), patch("src.sources.shared.euraxess_local.next_filtered_page",return_value=None):
                _,diag = collect_filtered(page,country_code="ES",max_pages=1,checkpoint=cursor,resume=True)
                self.assertTrue(diag["segment_complete"])
                self.assertFalse(diag["listing_complete"])
                self.assertEqual(diag["coverage"],"PARTIAL")
                self.assertIsNone(json.loads(cursor.read_text())["next_url"])
