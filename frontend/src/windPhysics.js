// Same scalar shelter model as wind_model.py; parity is checked against Python.
export function createWindSampler(field, windFrom) {
  const m = field.model;
  const angle = (windFrom + 180) * Math.PI / 180;
  const rx = -Math.sin(angle), ry = -Math.cos(angle);
  const belts = field.belts_xy.map(({a, b}) => {
    const ex = b[0]-a[0], ey = b[1]-a[1], length = Math.hypot(ex,ey);
    return {a, ex, ey, denominator: rx*ey-ry*ex, length};
  });
  return (x,y) => {
    let ratio=1;
    for (const b of belts) {
      if (b.length<1e-9 || Math.abs(b.denominator)<1e-9) continue;
      const qx=b.a[0]-x, qy=b.a[1]-y;
      const distance=(qx*b.ey-qy*b.ex)/b.denominator;
      const fraction=(qx*ry-qy*rx)/b.denominator;
      const q=distance/m.height;
      if (distance<0 || fraction< -1e-9 || fraction>1+1e-9 || q>=m.reach_h) continue;
      const t=Math.max(0,Math.min(1,(m.reach_h-q)/(m.reach_h-m.taper_start_h)));
      const taper=t*t*(3-2*t);
      const incidence=Math.min(1,Math.abs(b.denominator)/b.length);
      ratio=Math.min(ratio,1-incidence*(1-m.porosity)*Math.exp(-m.decay*q)*taper);
    }
    return ratio;
  };
}
