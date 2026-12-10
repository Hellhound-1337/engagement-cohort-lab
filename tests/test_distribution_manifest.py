import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from distribution_manifest import canonical, validate_aggregate, verify_checkout_blob, ROOT, REL


class DistributionRecipe(unittest.TestCase):
    def test_no_rows_and_stable_reviewed_expected_results(self):
        recipe=validate_aggregate((ROOT/REL).read_bytes())
        self.assertFalse(recipe["default_requires_raw_archive"])
        self.assertFalse(recipe["includes_source_rows_or_identifiers"])
        self.assertEqual(recipe["january_2011"]["2"],{"eligible":417,"returned":111})
        self.assertEqual(sum(recipe["cell_states"].values()),33)
        self.assertEqual(canonical(recipe),canonical(dict(reversed(list(recipe.items())))))

    def test_rejects_extra_fields_even_before_schema_validation(self):
        raw=(ROOT/REL).read_bytes()
        doc=json.loads(raw)
        doc["cells"][0]["customer_id"]="invalid"
        with self.assertRaisesRegex(ValueError,"reviewed bytes"):
            validate_aggregate(canonical(doc))

    def test_worktree_content_check_not_just_git_index(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            candidate=root/"tracked.txt"
            candidate.write_bytes(b"exact")
            verify_checkout_blob(root,"tracked.txt",b"exact")
            candidate.write_bytes(b"exact!")
            with self.assertRaisesRegex(ValueError,"Checkout bytes differ"):
                verify_checkout_blob(root,"tracked.txt",b"exact")
            target=root/"link.txt"
            target.symlink_to(candidate)
            with self.assertRaisesRegex(ValueError,"ordinary checkout file"):
                verify_checkout_blob(root,"link.txt",b"exact!")
