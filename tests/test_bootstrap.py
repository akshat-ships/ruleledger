from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BootstrapTests(unittest.TestCase):
    def test_repository_layout(self):
        for name in ('backend', 'frontend', 'integrations', 'infrastructure', 'evaluation', 'docs'):
            with self.subTest(directory=name):
                self.assertTrue((ROOT / name).is_dir())

    def test_baseline_documents(self):
        for name in ('product/CHARTER.md', 'architecture/MIGRATION_ASSESSMENT.md', 'engineering/WORKFLOW.md', 'operations/DEPLOYMENT.md'):
            with self.subTest(document=name):
                self.assertTrue((ROOT / 'docs' / name).is_file())

    def test_sensitive_paths_not_in_bootstrap(self):
        for name in ('.env', '.pgdata', 'data', 'logs', '.aws'):
            with self.subTest(path=name):
                self.assertFalse((ROOT / name).exists())
