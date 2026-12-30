import unittest

from matching import compare, decide, normalize
from run import catalog_data, evaluate, load
from search import candidate_query


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog_data()
        self.records = {row["record_id"]: normalize(row) for row in load("dev") + load("holdout")}

    def scored(self, record_id, ids):
        return [
            {"entity_id": entity_id, **compare(self.records[record_id], self.catalog[entity_id])}
            for entity_id in ids
        ]

    def test_normalization(self):
        result = self.records["d07"]
        self.assertEqual(result["names"], ["서림바이오"])
        self.assertEqual(self.records["d01"]["domain"], "blueharbor.example")
        self.assertEqual(self.records["d01"]["names"], ["blue harbor robotics"])

    def test_shared_domain_conflict_and_ambiguity(self):
        self.assertEqual(decide(self.scored("d01", ["C01", "C02", "C03"]))["entity_id"], "C01")
        self.assertEqual(decide(self.scored("d03", ["C01", "C02", "C03"]))["status"], "review")
        self.assertEqual(decide(self.scored("h11", ["C11", "C12"]))["reason"], "ambiguous_candidates")

    def test_registry_conflict_blocks_name_and_domain(self):
        self.assertTrue(compare(self.records["h12"], self.catalog["C09"])["blocked"])
        self.assertEqual(decide(self.scored("h12", ["C09"]))["status"], "no_match")

    def test_registry_wins_with_stale_domain(self):
        self.assertEqual(decide(self.scored("d06", ["C06", "C07"]))["reason"], "registry")

    def test_registry_precedes_high_nonregistry_score(self):
        row = dict(self.catalog["C06"])
        row["registration_key"] = ""
        scored = self.scored("d06", ["C06"])
        scored.insert(0, {"entity_id": "C00", **compare(self.records["d06"], row), "score": 1.0})
        self.assertEqual(decide(scored)["entity_id"], "C06")

    def test_review_requires_corroboration(self):
        self.assertEqual(decide(self.scored("h15", ["C13"]))["reason"], "insufficient_evidence")
        self.assertEqual(decide(self.scored("h14", ["C14"]))["entity_id"], "C14")

    def test_evaluation_counts_wrong_link_as_fp_and_fn(self):
        row = {"source": "s", "record_id": "1", "entity_id": "C02", "status": "matched",
               "candidates": [{"entity_id": "C01"}, {"entity_id": "C02"}]}
        truth = [{"source": "s", "record_id": "1", "entity_id": "C01", "scenario": "wrong"}]
        result = evaluate([row], truth, "resolution")
        self.assertEqual((result["tp"], result["fp"], result["fn"], result["candidate_recall"]), (0, 1, 1, 1.0))

    def test_search_empty_input(self):
        row = normalize({"name": ""})
        self.assertEqual(candidate_query(row, 5)["query"], {"match_none": {}})


if __name__ == "__main__":
    unittest.main()
