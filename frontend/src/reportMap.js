import { createWindSampler } from './windPhysics.js';
import { formatLength } from './resultFormat.js';

const WIDTH = 760;
const HEIGHT = 408;

function zonePath(bounds, sampleAt) {
  const step = 1.5;
  const parts = [];
  for (let y = Math.floor(bounds.top); y < bounds.bottom; y += step) {
    let start = null;
    for (let x = Math.floor(bounds.left); x < bounds.right + step; x += step) {
      const sheltered = x < bounds.right && sampleAt(x + step / 2, y + step / 2) <= 0.9;
      if (sheltered && start === null) start = x;
      if (!sheltered && start !== null) {
        parts.push(`M${start} ${y}H${x}v${step}H${start}Z`);
        start = null;
      }
    }
  }
  return parts.join('');
}

export function reportMap(parcel, option, sector) {
  const field = option.wind_field;
  const [lon0, lat0] = field.origin;
  const metresPerDegree = Math.PI / 180 * 6371008.8;
  const longitudeScale = metresPerDegree * Math.cos(lat0 * Math.PI / 180);
  const ring = parcel.map(({ lon, lat }) => [(lon - lon0) * longitudeScale, (lat - lat0) * metresPerDegree]);
  const points = [...ring, ...field.belts_xy.flatMap(belt => [belt.a, belt.b])];
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  // Both axes use the same metre scale, with space for the north arrow and legend.
  const scale = Math.min((WIDTH - 135) / Math.max(1, maxX - minX), (HEIGHT - 102) / Math.max(1, maxY - minY));
  const originX = WIDTH / 2 - scale * (minX + maxX) / 2;
  const originY = HEIGHT / 2 + scale * (minY + maxY) / 2;
  const project = ([x, y]) => [originX + x * scale, originY - y * scale];
  const screenRing = ring.map(project);
  const path = points => points.map(([x, y], index) => `${index ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`).join(' ');
  const outline = `${path(screenRing)} Z`;
  const belts = field.belts_xy.map(belt => [project(belt.a), project(belt.b)]);
  const beltPath = belts.map(path).join(' ');

  const screenX = screenRing.map(p => p[0]), screenY = screenRing.map(p => p[1]);
  const frame = { left: Math.min(...screenX), right: Math.max(...screenX), top: Math.min(...screenY), bottom: Math.max(...screenY) };
  const sampler = createWindSampler(field, sector.wind_from);
  const coverage = belts.length ? zonePath(frame, (x, y) => sampler((x - originX) / scale, (originY - y) / scale)) : '';

  const labels = belts.map(([a, b], index) => {
    const x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2;
    const label = (option.belt_ids?.[index] ?? index) + 1;
    return `<circle cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="10" fill="#fff" stroke="#295e43" stroke-width="1.6"/><text x="${x.toFixed(2)}" y="${y.toFixed(2)}" class="map-belt-label">${label}</text>`;
  }).join('');
  const targetMeters = 100 / scale;
  const unit = 10 ** Math.floor(Math.log10(targetMeters));
  const scaleMeters = [5, 2, 1].find(value => value * unit <= targetMeters) * unit;
  const scalePixels = scaleMeters * scale;
  const flowAngle = (sector.wind_from + 180) % 360;
  return `<svg class="report-map" viewBox="0 0 ${WIDTH} ${HEIGHT}" role="img" aria-label="Схема поля, лесополос и зоны ослабления ветра">
    <defs>
      <pattern id="map-grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#dee7df" stroke-width="1"/></pattern>
      <clipPath id="report-field-clip"><path d="${outline}"/></clipPath>
    </defs>
    <rect width="${WIDTH}" height="${HEIGHT}" fill="#f3f6f0"/>
    <rect width="${WIDTH}" height="${HEIGHT}" fill="url(#map-grid)"/>
    <path d="${outline}" fill="#fbfcf7"/>
    <path d="${coverage}" clip-path="url(#report-field-clip)" fill="#a7dac0"/>
    <path d="${outline}" fill="none" stroke="#6d806e" stroke-width="1.7" stroke-linejoin="round"/>
    <path d="${beltPath}" fill="none" stroke="#fff" stroke-width="9" stroke-linecap="round"/>
    <path d="${beltPath}" fill="none" stroke="#295e43" stroke-width="5.5" stroke-linecap="round"/>
    ${labels}
    <g transform="translate(31 53)" class="map-caption"><path d="M0 -13L-5 1L0 -2L5 1ZM0 -8V14" fill="#3c574a" stroke="#3c574a"/><text x="0" y="-20" text-anchor="middle">С</text></g>
    <g transform="translate(710 52)"><circle r="23" fill="#fff" stroke="#d2e0d4"/><path d="M0 13V-13M-5 -8L0 -13L5 -8" transform="rotate(${flowAngle})" fill="none" stroke="#317154" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/><text y="38" class="map-caption" text-anchor="middle">Ветер</text></g>
    <g transform="translate(24 ${HEIGHT - 24})" class="map-caption"><path d="M0 -5V0H${scalePixels.toFixed(2)}V-5" fill="none" stroke="#486353"/><text y="-10">${formatLength(scaleMeters)}</text></g>
  </svg>`;
}
