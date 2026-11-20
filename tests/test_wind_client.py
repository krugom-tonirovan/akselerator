"""The animated wind must use the same numeric model as the server."""
import json
from pathlib import Path
import random
import shutil
import subprocess
import unittest
from wind_model import field_ratio


@unittest.skipUnless(shutil.which('node'), 'Node.js required for browser-model parity')
class ClientWindTests(unittest.TestCase):
    def test_client_matches_server_before_at_and_behind_belts(self):
        rng=random.Random(17)
        belts=[{'a':[-100,0],'b':[100,0]},{'a':[0,80],'b':[160,240]}]
        points=[[rng.uniform(-400,400),rng.uniform(-400,400)] for _ in range(500)]
        points += [[0,0],[-100,0],[100,0],[100.01,0],[0,300],[0,299.999],[0,-.001]]
        field={'model':{'height':15,'porosity':.35,'decay':.15,'taper_start_h':15,'reach_h':20},'belts_xy':belts}
        script="""import {createWindSampler} from './frontend/src/windPhysics.js';
let input='';for await(const c of process.stdin)input+=c;
const d=JSON.parse(input);console.log(JSON.stringify(d.directions.map(angle=>{
const sample=createWindSampler(d.field,angle);return d.points.map(p=>sample(...p));})));"""
        directions=list(range(0,360,45))
        result=subprocess.run(['node','--input-type=module','-e',script],input=json.dumps({'field':field,'points':points,'directions':directions}),text=True,capture_output=True,check=True,cwd=Path(__file__).resolve().parents[1])
        for direction,values in zip(directions,json.loads(result.stdout)):
            for point,actual in zip(points,values):
                self.assertAlmostEqual(actual,field_ratio(*point,belts,direction,15,.35),places=10)
