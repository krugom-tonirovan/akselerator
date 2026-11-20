import unittest

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from gis_assessment import _landcover_summary, _terrain_summary
from server import line_is_outside_polygon


class GisTests(unittest.TestCase):
    def test_plane_slope_in_degrees(self):
        values=np.tile(np.arange(5,dtype='float32')*11.132,(5,1))
        with MemoryFile() as memory:
            with memory.open(driver='GTiff',height=5,width=5,count=1,dtype='float32',crs='EPSG:4326',transform=from_origin(0,.0005,.0001,.0001),nodata=-9999) as dataset:
                dataset.write(values,1)
                result=_terrain_summary(dataset,[(.00025,.00025)])
        self.assertEqual(result['samples'],1)
        self.assertAlmostEqual(result['mean_slope_deg'],45,places=2)
        self.assertEqual(result['downslope_azimuth_deg'],270)

    def test_single_water_pixel_blocks_and_nodata_is_not_land(self):
        values=np.array([[30,80,0]],dtype='uint8')
        with MemoryFile() as memory:
            with memory.open(driver='GTiff',height=1,width=3,count=1,dtype='uint8',crs='EPSG:4326',transform=from_origin(0,1,1,1),nodata=0) as dataset:
                dataset.write(values,1)
                result=_landcover_summary(dataset,[(.5,.5),(1.5,.5),(2.5,.5),(4,.5)])
        self.assertTrue(result['blocked'])
        self.assertEqual(result['samples'],2)
        self.assertEqual(result['hard_conflict_pct'],50)

    def test_narrow_crossing_between_samples_is_rejected(self):
        polygon=[(1,-1),(2,-1),(2,1),(1,1),(1,-1)]
        self.assertFalse(line_is_outside_polygon((0,0),(10,0),polygon,spacing_m=5,min_clearance_m=0))


if __name__=='__main__':unittest.main()
