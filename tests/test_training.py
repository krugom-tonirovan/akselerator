"""Run with requirements-training.txt installed; these tests do not overwrite the model."""
import csv
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from sklearn.ensemble import RandomForestClassifier
    from tools.train_elista import read_rp5, export_tree, parse_visibility, maximum_valid_gust
    TRAINING_AVAILABLE = True
except ImportError:
    TRAINING_AVAILABLE = False

import server


@unittest.skipUnless(TRAINING_AVAILABLE, 'Install requirements-training.txt for training checks')
class TrainingTests(unittest.TestCase):
    def test_corrupted_gust_does_not_contaminate_features(self):
        self.assertEqual(maximum_valid_gust(0,[46203,1,None]),1)
        self.assertEqual(maximum_valid_gust(12,[None,-1,8]),12)
        self.assertEqual(maximum_valid_gust(12,[18,20]),20)

    def test_rp5_converts_fixed_archive_clock_to_utc_across_year(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'rp5.csv'
            with path.open('w',encoding='cp1251',newline='') as stream:
                writer=csv.writer(stream,delimiter=';')
                writer.writerow(['Местное время в Элисте','T','U','Ff','ff10','ff3','VV'])
                writer.writerow(['01.01.2024 00:00','10','30','7','','','10'])
            rows=read_rp5(path)
        self.assertIn(dt.datetime(2023,12,31,21),rows)
        self.assertNotIn(dt.datetime(2024,1,1,0),rows)

    def test_visibility_units(self):
        self.assertAlmostEqual(parse_visibility('100-200'),.15)
        self.assertEqual(parse_visibility('10,0'),10)
        self.assertEqual(parse_visibility('менее 0.05'),.025)
        self.assertIsNone(parse_visibility(''))

    def test_export_matches_sklearn_including_threshold_rounding(self):
        rng=np.random.default_rng(17)
        X=rng.normal(size=(120,9)); y=(X[:,0]+X[:,2]>.25).astype(int)
        forest=RandomForestClassifier(n_estimators=12,max_depth=5,random_state=19).fit(X,y)
        artifact={'trees':[export_tree(tree,1) for tree in forest.estimators_]}
        queries=list(rng.normal(size=(50,9)))
        for estimator in forest.estimators_:
            feature=estimator.tree_.feature[0]; threshold=estimator.tree_.threshold[0]
            for offset in [-1e-10,0,1e-10]:
                row=np.zeros(9); row[feature]=threshold+offset; queries.append(row)
        expected=forest.predict_proba(queries)[:,1]
        with patch.object(server,'load_model',return_value=artifact):
            actual=[server.rf_predict(row) for row in queries]
        np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-14)


if __name__=='__main__': unittest.main()
