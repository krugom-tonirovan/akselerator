import { createWindSampler } from './windPhysics.js';
import { DIR_NAMES, escapeHtml, formatNumber } from './resultFormat.js';

export function windMetrics(sector, areaHa) {
  return {
    meanSpeed: sector.speed_ms * sector.field_mean_ratio,
    reductionPct: (1 - sector.field_mean_ratio) * 100,
    shelteredHa: areaHa * sector.sheltered_share_10pct,
  };
}

export function directionRows(result, option) {
  const counts = new Map((result.direction_counts || []).map(sector => [sector.wind_from, sector.count]));
  return option.wind_field.scenarios.map(sector => ({
    ...sector,
    ...windMetrics(sector, result.area_ha),
    count: counts.get(sector.wind_from),
  }));
}

export function directionSource(result) {
  const count = (result.direction_counts || []).reduce((total, sector) => total + sector.count, 0);
  return count
    ? `Элиста · ${result.scenario.period || '2010–2024'} · ${formatNumber(count, 0)} срока с пыльной бурей`
    : 'Направление задано в условиях расчёта';
}

function rosePoint(angle, distance) {
  const radians = angle * Math.PI / 180;
  return `${(120 + Math.sin(radians) * distance).toFixed(2)} ${(110 - Math.cos(radians) * distance).toFixed(2)}`;
}

function wedge(angle, radius, halfAngle) {
  return `M120 110 L${rosePoint(angle - halfAngle, radius)} A${radius} ${radius} 0 0 1 ${rosePoint(angle + halfAngle, radius)} Z`;
}

function directionAction(sector, index, active) {
  const frequency = sector.count != null ? `, ${formatNumber(sector.weight * 100)}%, сроков: ${sector.count}` : '';
  return `data-wind-index="${index}" aria-pressed="${active}" aria-label="${escapeHtml(`Ветер из ${sector.sector_name}${frequency}`)}"`;
}

export function windRose(rows, selected, interactive = false) {
  const radius = 80;
  const rings = [0.25, 0.5, 0.75, 1].map(fraction => `<circle cx="120" cy="110" r="${radius * fraction}"/>`).join('');
  const axes = DIR_NAMES.map((_, index) => `M120 110 L${rosePoint(index * 45, radius)}`).join(' ');
  const directions = DIR_NAMES.map((label, index) => {
    const [x, y] = rosePoint(index * 45, 98).split(' ');
    return `<text x="${x}" y="${y}" class="rose-label">${label}</text>`;
  }).join('');
  const sectors = rows.map((sector, index) => {
    const active = index === selected;
    const angle = sector.wind_from;
    const petalRadius = Math.max(1, radius * sector.weight);
    const action = interactive ? ` role="button" tabindex="0" ${directionAction(sector, index, active)}` : '';
    const hitArea = interactive ? `<path d="${wedge(angle, 105, 21)}" class="rose-hit"/>` : '';
    const title = sector.count != null ? `${sector.sector_name} · ${formatNumber(sector.weight * 100)}% · сроков ${sector.count}` : sector.sector_name;
    return `<g class="rose-sector${active ? ' is-active' : ''}"${action}><title>${escapeHtml(title)}</title>${hitArea}<path d="${wedge(angle, petalRadius, 15)}" class="rose-petal"/><path d="M${rosePoint(angle - 11, 87)} A87 87 0 0 1 ${rosePoint(angle + 11, 87)}" class="rose-selection"/></g>`;
  }).join('');
  const scale = rows.some(sector => sector.count != null)
    ? [25, 50, 75, 100].map(value => `<text x="126" y="${110 - radius * value / 100 + 3}">${value}%</text>`).join('') : '';
  return `<svg class="wind-rose-svg" viewBox="0 0 240 220" ${interactive ? 'role="group"' : 'role="img"'} aria-label="Направления ветра">
    <g fill="none" stroke="#d5e2d7">${rings}<path d="${axes}"/></g>${sectors}
    <g class="rose-scale" pointer-events="none">${scale}</g><g pointer-events="none">${directions}</g><circle cx="120" cy="110" r="2" fill="#547767"/>
  </svg>`;
}

export function directionTable(rows, selected, interactive = false) {
  const body = rows.map((sector, index) => {
    const active = index === selected;
    const direction = escapeHtml(sector.sector_name);
    const label = interactive ? `<button type="button" ${directionAction(sector, index, active)}>${direction}</button>` : direction;
    const frequency = sector.count != null ? `${formatNumber(sector.weight * 100)}% <small>· ${sector.count}</small>` : '—';
    return `<tr${active ? ' class="is-active"' : ''}><th scope="row">${label}</th><td>${frequency}</td><td>${formatNumber(sector.meanSpeed, 2)}</td><td>${formatNumber(sector.shelteredHa)}</td></tr>`;
  }).join('');
  return `<table class="direction-table" aria-label="Эффект лесополос по направлениям">
    <thead><tr><th scope="col">Ветер</th><th scope="col">Доля · сроки</th><th scope="col">После, м/с</th><th scope="col">≥10%, га</th></tr></thead>
    <tbody>${body}</tbody>
  </table>`;
}

export function speedProfile(field, sector, belt) {
  const sample = createWindSampler({ ...field, belts_xy: [belt] }, sector.wind_from);
  const angle = (sector.wind_from + 180) * Math.PI / 180;
  const ux = Math.sin(angle), uy = Math.cos(angle);
  const midX = (belt.a[0] + belt.b[0]) / 2, midY = (belt.a[1] + belt.b[1]) / 2;
  const reach = field.model.height * field.model.reach_h;
  const x = fraction => 39 + fraction * 242;
  const y = ratio => 94 - ratio * 72;
  const curve = Array.from({ length: 61 }, (_, index) => {
    const fraction = index / 60;
    const distance = Math.max(0.001, reach * fraction);
    const ratio = sample(midX + ux * distance, midY + uy * distance);
    return `${index ? 'L' : 'M'}${x(fraction).toFixed(2)} ${y(ratio).toFixed(2)}`;
  }).join(' ');
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(fraction => `<text x="${x(fraction)}" y="111" text-anchor="middle">${formatNumber(reach * fraction, 0)}</text>`).join('');
  return `<svg class="speed-profile-svg" viewBox="0 0 300 122" role="img" aria-label="Скорость ветра за полосой в зависимости от расстояния">
    <g fill="none" stroke="#d5e2d7"><path d="M39 17V94H281 M39 58H281"/><path d="M39 22H281" stroke="#819783" stroke-dasharray="4 3"/></g>
    <path d="${curve} L281 94 H39 Z" fill="#e1f0e6"/><path d="${curve}" fill="none" stroke="#2e7352" stroke-width="2.3"/>
    <g fill="#4b6756" font-size="9" font-family="sans-serif">
      <text x="4" y="12">м/с</text><text x="34" y="25" text-anchor="end">${formatNumber(sector.speed_ms)}</text>
      <text x="34" y="61" text-anchor="end">${formatNumber(sector.speed_ms / 2)}</text><text x="34" y="97" text-anchor="end">0</text>${ticks}<text x="286" y="111">м</text>
    </g>
  </svg>`;
}
