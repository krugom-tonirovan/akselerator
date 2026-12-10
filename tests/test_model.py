import math
import unittest
from unittest.mock import patch

import server
from wind_model import SPECIES, belt_wind_ratio, field_ratio, profile_ratio

POLYGON = [[44.32,46.37],[44.326,46.37],[44.326,46.374],[44.32,46.374]]
WEATHER = {"temperature_c":25,"humidity":25,"wind_speed":12,"wind_gust":18,
           "wind_from":180,"visibility":4,"month":9}
# Regression: 181.78 ha field whose windward edges were wrongly rejected as cropland.
FIELD_181 = [[44.12961519373573,46.33753363433976],
             [44.12338960325803,46.318599319255775],
             [44.14032686784856,46.32489041231546],
             [44.14376009538762,46.33430989085642]]


class WindPhysicsTests(unittest.TestCase):
    belt = {"a":(-100,0),"b":(100,0)}

    def test_crosswind_profile_and_upwind(self):
        self.assertAlmostEqual(belt_wind_ratio(0,50,self.belt,180,10,.35),profile_ratio(5,.35))
        self.assertEqual(belt_wind_ratio(0,-50,self.belt,180,10,.35),1)

    def test_finite_belt_and_parallel_flow(self):
        self.assertEqual(belt_wind_ratio(101,50,self.belt,180,10,.35),1)
        self.assertEqual(belt_wind_ratio(0,50,self.belt,90,10,.35),1)

    def test_reverse_direction_reverses_wake(self):
        self.assertLess(belt_wind_ratio(0,-50,self.belt,0,10,.35),1)
        self.assertEqual(belt_wind_ratio(0,50,self.belt,0,10,.35),1)

    def test_height_and_porosity_sensitivity(self):
        self.assertLess(belt_wind_ratio(0,100,self.belt,180,20,.35),belt_wind_ratio(0,100,self.belt,180,10,.35))
        self.assertLess(profile_ratio(5,.2),profile_ratio(5,.7))

    def test_continuity_bounds_and_recovery(self):
        values=[profile_ratio(i/100,.35) for i in range(2201)]
        self.assertTrue(all(.35-1e-12<=v<=1 for v in values))
        self.assertTrue(all(a<=b for a,b in zip(values,values[1:])))
        self.assertAlmostEqual(profile_ratio(20-1e-7,.35),1,places=12)
        self.assertEqual(profile_ratio(25,.35),1)

    def test_duplicate_belts_do_not_multiply_shelter(self):
        self.assertEqual(field_ratio(0,50,[self.belt]*2,180,10,.35),field_ratio(0,50,[self.belt],180,10,.35))
        self.assertEqual(field_ratio(0,50,[],180,10,.35),1)


class SimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gis=patch.object(server,'assess_belts',side_effect=lambda lines:[{"available":False,"warnings":[]} for _ in lines])
        cls.gis.start()
        cls.result=server.simulate({'polygon':POLYGON,'weather':WEATHER})

    @classmethod
    def tearDownClass(cls): cls.gis.stop()

    def simulate(self,design):
        return server.simulate({'polygon':POLYGON,'weather':WEATHER,'design':design})

    def test_no_belts_equals_baseline_and_uniform_field(self):
        r=self.simulate({'selected_belts':[]})
        o=r['options'][0]
        self.assertAlmostEqual(o['risk'],r['baseline_risk'])
        self.assertEqual(o['mean_wind_ratio'],1)
        self.assertEqual(o['protected_share'],0)
        self.assertEqual(o['sheltered_share_10pct'],0)
        self.assertTrue(all(s['sheltered_share_10pct']==0 for s in o['wind_field']['scenarios']))
        self.assertTrue(all(v==1 for s in o['wind_field']['scenarios'] for v in s['ratios']))

    def test_species_defaults_and_custom_override(self):
        for species in SPECIES:
            r=self.simulate({'species':species['id']})
            self.assertEqual(r['design']['height'],species['height'])
            self.assertEqual(r['design']['porosity'],species['porosity'])
        a=self.simulate({'species':'elm','height':15,'porosity':.35})
        b=self.simulate({'species':'poplar','height':15,'porosity':.35})
        self.assertEqual(a['options'],b['options'])

    def test_candidates_stable_across_species(self):
        a=self.simulate({'species':'elm'})
        b=self.simulate({'species':'poplar'})
        self.assertEqual([(belt['id'],belt['line']) for belt in a['available_belts']],
                         [(belt['id'],belt['line']) for belt in b['available_belts']])

    def test_extended_domain_includes_wind_outside_field(self):
        field=self.result['options'][-1]['wind_field']
        self.assertLess(field['bounds'][0][0],min(p[0] for p in POLYGON))
        self.assertGreater(field['bounds'][1][1],max(p[1] for p in POLYGON))

    def test_concave_corner_trims_ends_instead_of_discarding_edge(self):
        polygon=[(0,0),(100,0),(100,50),(50,50),(50,100),(0,100),(0,0)]
        # Offset from the inward vertical edge; the lower end touches the notch.
        segment=server.trim_external_segment((60,50),(60,100),polygon)
        self.assertIsNotNone(segment)
        self.assertGreater(segment[0][1],50)
        self.assertTrue(server.line_is_outside_polygon(*segment,polygon,min_clearance_m=5))

    def test_adjacent_recommended_belts_meet_at_the_outer_corner(self):
        result = server.simulate({'polygon': FIELD_181})
        option = next(option for option in result['options'] if option['recommended'])
        first, second = option['wind_field']['belts_xy']
        self.assertEqual(len(set(first.values()) & set(second.values())), 1)
        first_line, second_line = option['lines']
        self.assertEqual(len(set(map(tuple, first_line)) & set(map(tuple, second_line))), 1)
        polygon, _, _ = server.local_polygon(FIELD_181)
        for belt in (first, second):
            self.assertTrue(server.line_is_outside_polygon(belt['a'], belt['b'], polygon, min_clearance_m=5))
        self.assertAlmostEqual(option['length_m'], sum(math.dist(belt['a'], belt['b']) for belt in (first, second)))

    def test_mapped_corner_conflict_keeps_usable_unjoined_sides(self):
        east = max(point[0] for point in POLYGON)
        south = min(point[1] for point in POLYGON)

        def corner_water(lines):
            return [{
                'available': True, 'landcover_samples': 100, 'warnings': [],
                'blocked': any(lon > east and lat < south for lon, lat in line),
            } for line in lines]

        with patch.object(server, 'assess_belts', side_effect=corner_water):
            result = server.simulate({'polygon': POLYGON, 'weather': dict(WEATHER, wind_from=135)})
        self.assertEqual(len(result['available_belts']), 2)
        self.assertEqual(result['selected_strips'], 2)
        for belt in result['available_belts']:
            self.assertFalse(corner_water([belt['line']])[0]['blocked'])

    def test_taller_belt_increases_shelter_on_fixed_plan(self):
        a=self.simulate({'height':8,'selected_belts':[0]})['options'][0]
        b=self.simulate({'height':25,'selected_belts':[0]})['options'][0]
        self.assertLess(b['mean_wind_ratio'],a['mean_wind_ratio'])

    def test_visual_grid_matches_calculation_function(self):
        result=self.result
        option=result['options'][-1]
        field=option['wind_field']; n=field['size']
        polygon,lon0,lat0=server.local_polygon(POLYGON)
        lat_scale=math.pi/180*server.EARTH_RADIUS_M
        lon_scale=lat_scale*math.cos(math.radians(lat0))
        def local(point):return ((point[0]-lon0)*lon_scale,(point[1]-lat0)*lat_scale)
        belts=[{'a':local(line[0]),'b':local(line[1])} for line in option['lines']]
        sw,ne=[local(p) for p in field['bounds']]
        for scenario in field['scenarios']:
            for ix,iy in [(0,0),(24,24),(48,48),(12,6),(36,2)]:
                x=sw[0]+ix*(ne[0]-sw[0])/(n-1);y=sw[1]+iy*(ne[1]-sw[1])/(n-1)
                expected=field_ratio(x,y,belts,scenario['wind_from'],15,.35)
                self.assertAlmostEqual(expected,scenario['ratios'][iy*n+ix],places=8)

    def test_mean_matches_interior_quadrature(self):
        polygon,lon0,lat0=server.local_polygon(POLYGON)
        points=server.grid_points(polygon,1,0,0,1,33)
        r=self.result; o=r['options'][-1]
        scale=math.pi/180*server.EARTH_RADIUS_M
        def local(p):return ((p[0]-lon0)*scale*math.cos(math.radians(lat0)),(p[1]-lat0)*scale)
        belts=[{'a':local(line[0]),'b':local(line[1])} for line in o['lines']]
        ratios=[field_ratio(x,y,belts,180,15,.35) for x,y,_,_ in points]
        self.assertAlmostEqual(sum(ratios)/len(ratios),o['mean_wind_ratio'],places=9)

    def test_sheltered_area_uses_field_interior_and_selected_direction(self):
        r=server.simulate({'polygon':FIELD_181})
        o=next(o for o in r['options'] if o['recommended'])
        polygon,_,_=server.local_polygon(FIELD_181)
        points=server.grid_points(polygon,1,0,0,1,33)
        sectors=o['wind_field']['scenarios']
        for s in sectors:
            ratios=[field_ratio(x,y,o['wind_field']['belts_xy'],s['wind_from'],15,.35) for x,y,_,_ in points]
            expected=sum(r<=.9 for r in ratios)/len(ratios)
            self.assertAlmostEqual(s['sheltered_share_10pct'],expected)
            self.assertLessEqual(s['sheltered_share_10pct'],s['protected_share'])
        self.assertAlmostEqual(sum(s['weight']*s['sheltered_share_10pct'] for s in sectors),o['sheltered_share_10pct'])

    def test_ten_percent_threshold_excludes_weak_attenuation(self):
        for ratio,expected in [(.95,0),(.9,1),(.8,1)]:
            with self.subTest(ratio=ratio), patch.object(server,'belt_wind_ratio',return_value=ratio), patch.object(server,'rf_predict',return_value=.5):
                o=self.simulate({'selected_belts':[0]})['options'][0]
                self.assertEqual(o['sheltered_share_10pct'],expected)
                self.assertEqual(o['protected_share'],1)

    def test_wind_override_preserves_rose_and_does_not_change_archive(self):
        original=dict(server.load_model()['reference_scenario'])
        results=[server.simulate({'polygon':POLYGON,'wind_override':{'wind_speed':speed,'wind_gust':speed+5}}) for speed in (6,18)]
        self.assertEqual(server.load_model()['reference_scenario'],original)
        self.assertEqual(results[0]['direction_counts'],results[1]['direction_counts'])
        for r,speed in zip(results,(6,18)):
            self.assertEqual(r['scenario']['wind_speed'],speed)
            self.assertTrue(r['scenario']['wind_overridden'])
            self.assertTrue(all(s['speed_ms']==speed for s in r['options'][-1]['wind_field']['scenarios']))
        self.assertAlmostEqual(results[0]['options'][-1]['mean_wind_ratio'],results[1]['options'][-1]['mean_wind_ratio'])

    def test_drawn_belt_inside_field_is_used_without_relocation(self):
        line=[[44.32,46.371],[44.326,46.371]]
        r=server.simulate({'polygon':POLYGON,'weather':WEATHER,'design':{'custom_belts':[line]}})
        o=r['options'][0]
        self.assertEqual(r['selection_mode'],'drawn')
        for expected,actual in zip(line,o['lines'][0]):
            for a,b in zip(expected,actual):self.assertAlmostEqual(a,b,places=10)
        self.assertLess(o['mean_wind_ratio'],1)
        self.assertEqual(o['offsets_m'],[0])
        reverse=server.simulate({'polygon':POLYGON,'weather':WEATHER,'design':{'custom_belts':[line[::-1]]}})
        self.assertAlmostEqual(o['mean_wind_ratio'],reverse['options'][0]['mean_wind_ratio'])

    def test_empty_and_disabled_drawn_belts_are_baseline(self):
        for design in ({'custom_belts':[]},{'custom_belts':[[[44.32,46.371],[44.326,46.371]]],'selected_belts':[]}):
            r=server.simulate({'polygon':POLYGON,'design':design})
            self.assertEqual(r['selected_strips'],0)
            self.assertEqual(r['options'][0]['mean_wind_ratio'],1)
            self.assertAlmostEqual(r['options'][0]['risk'],r['baseline_risk'])
            self.assertEqual(r['recommended_belt_ids'],[])

    def test_drawn_conflicting_belt_remains_visible_for_simulation(self):
        with patch.object(server,'assess_belts',side_effect=lambda lines:[{'available':True,'blocked':True,'landcover_samples':100,'warnings':['water']} for _ in lines]):
            r=server.simulate({'polygon':POLYGON,'design':{'custom_belts':[[[44.32,46.371],[44.326,46.371]]]}})
        self.assertEqual(r['selected_strips'],1)
        self.assertTrue(r['options'][0]['gis_lines'][0]['blocked'])
        self.assertEqual(r['selection_mode'],'drawn')

    def test_invalid_drawn_lines_and_wind_override(self):
        for lines in [None,'bad',[[]],[[[0,0],[0,0]]],[[[44.32,46.37],[float('nan'),46.37]]],[[[44.32,46.37],[45,47]]],[[[44.32,46.371],[44.326,46.371]]]*33]:
            with self.subTest(lines=lines),self.assertRaises(ValueError):server.simulate({'polygon':POLYGON,'design':{'custom_belts':lines}})
        for override in ['bad',{}, {'wind_speed':0},{'wind_speed':61},{'wind_speed':12,'wind_gust':10},{'wind_speed':12,'wind_gust':float('nan')}]:
            with self.subTest(override=override),self.assertRaises(ValueError):server.simulate({'polygon':POLYGON,'wind_override':override})

    def test_triangle_and_polygon_orientation(self):
        r=server.simulate({'polygon':POLYGON[:3],'weather':WEATHER})
        self.assertGreater(r['area_ha'],0)
        a=server.simulate({'polygon':list(reversed(POLYGON)),'weather':WEATHER})
        self.assertAlmostEqual(a['options'][-1]['mean_wind_ratio'],self.result['options'][-1]['mean_wind_ratio'])

    def test_concave_samples_remain_inside(self):
        polygon=[(0,0),(100,0),(100,10),(10,10),(10,100),(0,100),(0,0)]
        self.assertTrue(all(server.point_in_polygon((x,y),polygon) for x,y,_,_ in server.grid_points(polygon,1,0,0,1)))

    def test_invalid_inputs(self):
        for design in [{'species':'unknown'},{'height':float('nan')},{'height':True},{'height':0},{'porosity':1},{'selected_belts':[999]},{'selected_belts':[True]}]:
            with self.subTest(design=design), self.assertRaises(ValueError): self.simulate(design)
        for weather in ['bad',[]]:
            with self.assertRaises(ValueError):server.simulate({'polygon':POLYGON,'weather':weather})
        with self.assertRaises(ValueError):server.simulate({'polygon':[POLYGON[0],POLYGON[2],POLYGON[1],POLYGON[3]]})

    def test_index_increase_is_not_hidden(self):
        with patch.object(server,'rf_predict',side_effect=lambda features:1-features[2]/60):
            r=self.simulate({'selected_belts':[0]})
        self.assertLess(r['options'][0]['reduction_pct'],0)

    def test_automatic_direction_weights(self):
        r=server.simulate({'polygon':POLYGON})
        self.assertAlmostEqual(sum(s['weight'] for s in r['options'][-1]['wind_field']['scenarios']),1)

    def test_sector_indices_reconstruct_weighted_index(self):
        r=server.simulate({'polygon':POLYGON})
        for option in r['options']:
            sectors=option['wind_field']['scenarios']
            self.assertAlmostEqual(sum(s['weight']*s['risk'] for s in sectors),option['risk'])
            self.assertAlmostEqual(sum(s['weight']*s['baseline_risk'] for s in sectors),r['baseline_risk'])
            self.assertAlmostEqual(sum(s['weight']*s['protected_share'] for s in sectors),option['protected_share'])

    def test_cropland_does_not_remove_windward_edges(self):
        def farmland(lines):
            return [{'available':True,'landcover_samples':100,'cropland_pct':100,
                     'blocked':False,'warnings':[]} for _ in lines]
        with patch.object(server,'assess_belts',side_effect=farmland):
            r=server.simulate({'polygon':FIELD_181})
        o=next(o for o in r['options'] if o['recommended'])
        self.assertEqual(len(r['available_belts']),4)
        self.assertEqual(o['strips'],2)
        self.assertLess(o['mean_wind_ratio'],.95)
        se=next(s for s in o['wind_field']['scenarios'] if s['wind_from']==135)
        self.assertLess(se['field_mean_ratio'],.95)

    def test_only_ineffective_remaining_edge_does_not_force_recommendation(self):
        def only_north(lines):
            return [{'available':True,'landcover_samples':100,'cropland_pct':0,
                     'blocked':sum(p[1] for p in line)/len(line)<46.334,
                     'warnings':[]} for line in lines]
        with patch.object(server,'assess_belts',side_effect=only_north):
            r=server.simulate({'polygon':FIELD_181})
        self.assertEqual(len(r['available_belts']),1)
        self.assertEqual(r['selected_belt_ids'],[])
        self.assertEqual(r['options'][0]['strips'],0)
        self.assertAlmostEqual(r['options'][0]['risk'],r['baseline_risk'])
        self.assertEqual(len(r['excluded_sides']),3)

    def test_weather_classifier_cannot_redirect_shelter_plan(self):
        expected=server.simulate({'polygon':FIELD_181})
        with patch.object(server,'rf_predict',side_effect=lambda features:1-features[2]/60):
            opposite=server.simulate({'polygon':FIELD_181})
        self.assertEqual(expected['selected_belt_ids'],opposite['selected_belt_ids'])
        self.assertLess(opposite['options'][-1]['reduction_pct'],0)

    def test_sector_index_matches_direct_rf_on_field(self):
        r=self.result
        o=r['options'][-1]
        polygon,lon0,lat0=server.local_polygon(POLYGON)
        points=server.grid_points(polygon,1,0,0,1,33)
        field=o['wind_field']
        belts=field['belts_xy']
        s=field['scenarios'][0]
        expected=sum(server.rf_predict(server.weather_features(WEATHER,field_ratio(x,y,belts,s['wind_from'],15,.35))) for x,y,_,_ in points)/len(points)
        self.assertAlmostEqual(s['risk'],expected)
        self.assertAlmostEqual(s['baseline_risk'],server.rf_predict(server.weather_features(WEATHER)))


if __name__=='__main__':unittest.main()
