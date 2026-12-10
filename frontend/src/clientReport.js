import reportStyles from './clientReport.css?inline';
import { reportMap } from './reportMap.js';
import { DIR_NAMES, escapeHtml, formatLength, formatNumber, stripLabel } from './resultFormat.js';
import { directionRows, directionSource, directionTable, windMetrics, windRose } from './windCharts.js';

function table(headers, rows, selected = -1) {
  return `<table><thead><tr>${headers.map(header => `<th scope="col">${escapeHtml(header)}</th>`).join('')}</tr></thead><tbody>${rows.map((row, index) =>
    `<tr${index === selected ? ' class="is-active"' : ''}>${row.map((value, column) => column === 0
      ? `<th scope="row">${escapeHtml(value)}</th>` : `<td>${escapeHtml(value)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
}

function reportGis(option) {
  const gis = option.gis_assessment;
  if (!option.strips) return 'Выберите полосы, чтобы проверить места посадки по картам.';
  if (!gis?.available) return gis?.reason || 'Для выбранных линий нет предварительной оценки по картам.';
  const checked = (option.gis_lines || []).filter(line => line.landcover_samples).length;
  const blocked = gis.blocked_belts || 0;
  const landcover = checked ? `Земной покров проверен для ${checked} из ${option.strips} линий. Линий с отметками застройки или воды: ${blocked}.` : 'По этим линиям нет покрытия карты земного покрова.';
  const terrain = gis.mean_slope_deg != null ? ` Средний уклон вдоль линий по DEM — ${formatNumber(gis.mean_slope_deg)}°.` : '';
  return `${landcover}${terrain}`;
}

function technicalRows(scenario, gis) {
  const months = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
  const soilNames = {
    clay_pct_0_5cm: 'Глина, 0–5 см', clay_pct_15_30cm: 'Глина, 15–30 см',
    sand_pct_0_5cm: 'Песок, 0–5 см', sand_pct_15_30cm: 'Песок, 15–30 см',
    ph_h2o_0_5cm: 'pH, 0–5 см', ph_h2o_15_30cm: 'pH, 15–30 см',
    organic_carbon_g_kg_0_5cm: 'Органический углерод, 0–5 см', organic_carbon_g_kg_15_30cm: 'Органический углерод, 15–30 см',
  };
  return [
    ['Температура и влажность', `${formatNumber(scenario.temperature_c)} °C · ${formatNumber(scenario.humidity)}%`],
    ['Видимость и месяц', `${formatNumber(scenario.visibility)} км · ${months[Number(scenario.month) - 1] || '—'}`],
    ...Object.entries(gis?.landcover_shares_pct || {}).map(([name, share]) => [name, `${formatNumber(share)}%`]),
    ...Object.entries(gis?.soil || {}).map(([key, value]) => [soilNames[key] || key, `${formatNumber(value)}${key.includes('_pct_') ? '%' : key.startsWith('organic_') ? ' г/кг' : ''}`]),
  ];
}

export function clientReport(result, option, parcel, directionIndex) {
  const sectors = directionRows(result, option);
  const sector = sectors[directionIndex];
  const { scenario, area_ha: areaHa, design } = result;
  const to = DIR_NAMES[Math.round((sector.wind_from + 180) / 45) % 8];
  const date = new Date().toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
  const conditions = [
    ['Направление и скорость', `${sector.sector_name} → ${to}, ${formatNumber(sector.speed_ms, 2)} м/с; порывы ${formatNumber(scenario.wind_gust)} м/с`],
    ['Насаждения', `${design.species_name} · высота ${formatNumber(design.height)} м · проницаемость ${formatNumber(design.porosity, 2)}`],
    ['Размещение', result.selection_mode === 'drawn' ? 'Полосы нанесены пользователем' : `Вдоль внешнего контура поля · отступ ${formatLength(result.setback_m)}`],
    ['Погодные данные', scenario.wind_overridden ? 'Скорость и порывы заданы пользователем' : (result.direction_counts?.length ? 'Типичные условия по архиву пыльных бурь' : 'Заданный сценарий')],
  ];
  const belts = new Map(result.available_belts.map(belt => [belt.id, belt]));
  const beltRows = option.belt_ids.map((id, index) => {
    const belt = belts.get(id);
    const gis = option.gis_lines?.[index];
    const check = !gis?.landcover_samples ? 'Нет данных о покрове' : gis.blocked ? 'Застройка или вода' : 'Конфликтов по покрову не найдено';
    return [`№${id + 1}`, `${formatNumber(belt.length_m, 0)} м`, check];
  });
  const variants = result.options.map(item => {
    const values = windMetrics(item.wind_field.scenarios[directionIndex], areaHa);
    return [stripLabel(item.strips), `${formatNumber(values.meanSpeed, 2)} м/с`, `${formatNumber(values.shelteredHa)} га`, formatLength(item.length_m)];
  });
  const comparison = variants.length > 1 ? `<section><h2>Сравнение схем · ветер из ${escapeHtml(sector.sector_name)}</h2>
    ${table(['Схема', 'После посадки', 'Зона ≥10%', 'Длина'], variants, result.options.indexOf(option))}</section>` : '';
  const conclusion = option.strips === 0
    ? 'В этом варианте лесополосы отключены. Скорость ветра на поле равна исходной.'
    : `При ветре ${sector.sector_name} → ${to} и исходной скорости ${formatNumber(sector.speed_ms, 2)} м/с выбранная схема даёт среднюю скорость ${formatNumber(sector.meanSpeed, 2)} м/с. Ослабление от 10% охватывает ${formatNumber(sector.shelteredHa)} га (${formatNumber(sector.sheltered_share_10pct * 100)}% поля).`;
  const [lon, lat] = option.wind_field.origin;
  return `<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Зелёный щит · Ветрозащита поля</title><style>${reportStyles}</style></head>
<body>
  <div class="report-toolbar"><span>Отчёт по выбранной схеме лесополос</span><button type="button" onclick="window.print()">Печать / PDF</button></div>
  <main>
    <section class="report-sheet" aria-label="Карта и результат">
      <div class="report-masthead"><strong>Зелёный щит</strong><span>${escapeHtml(date)}</span></div>
      <h1>Ветрозащита поля</h1>
      <p class="report-subtitle">${formatNumber(areaHa)} га · ${stripLabel(option.strips)} · ${formatLength(option.length_m)} посадки</p>
      <div class="report-metrics">
        <div><span>Средняя скорость по полю</span><strong>${formatNumber(sector.speed_ms, 2)} → ${formatNumber(sector.meanSpeed, 2)}</strong><span>м/с · без полос / с полосами</span></div>
        <div><span>Среднее ослабление</span><strong>${formatNumber(sector.reductionPct)}%</strong><span>по всему полю</span></div>
        <div><span>Площадь с ослаблением ≥10%</span><strong>${formatNumber(sector.shelteredHa)} га</strong><span>${formatNumber(sector.sheltered_share_10pct * 100)}% площади поля</span></div>
      </div>
      <figure>
        ${reportMap(parcel, option, sector)}
        <figcaption class="map-keys"><span><i></i>Контур поля</span><span><i class="belt-key"></i>Лесополосы</span><span><i class="zone-key"></i>Ослабление ≥10%</span><span>Ветер ${escapeHtml(sector.sector_name)} → ${to}</span></figcaption>
      </figure>
      <p class="report-message">${escapeHtml(conclusion)}</p>
      <dl class="report-conditions">${conditions.map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`).join('')}</dl>
      <p class="source-note">Координаты центра поля (WGS 84) — ${formatNumber(lat, 5)}°, ${formatNumber(lon, 5)}°. Площадь ослабления оценена по сетке внутри поля.</p>
    </section>
    <section class="report-sheet" aria-label="Направления и детали схемы">
      <div class="report-masthead"><strong>Зелёный щит</strong><span>Расчётная схема</span></div>
      <h2>Эффект при разных направлениях ветра</h2>
      <p class="report-subtitle">${escapeHtml(directionSource(result))}. Схема посадки одинакова для всех строк.</p>
      <div class="wind-report-grid">${windRose(sectors, directionIndex)}${directionTable(sectors, directionIndex)}</div>
      ${comparison}
      <section><h2>${result.selection_mode === 'drawn' ? 'Нарисованные лесополосы' : 'Лесополосы'}</h2>${beltRows.length ? table(['На карте', 'Длина', 'Проверка земного покрова'], beltRows) : '<p>Полосы не включены.</p>'}</section>
      <div class="metadata">
        <section><h3>Проверка места по картам</h3><p class="source-note">${escapeHtml(reportGis(option))} Дороги, права на землю и условия посадки уточняются на месте.</p></section>
        <section><h3>Как читать результат</h3><p class="source-note">Это расчётный сценарий. Порог 10% показывает зону ослабления ветра. Для оценки эффекта на участке нужны полевые измерения.</p></section>
      </div>
      <p class="source-note">Метеоданные: meteo.ru и RP5, станция Элиста (ВМО 34861). Карты предварительной проверки: Copernicus DEM, ESA WorldCover, SoilGrids.</p>
      <details class="report-technical"><summary>Технические подробности</summary>
        <p>${escapeHtml(scenario.basis)}</p><p>${escapeHtml(design.note)}</p><p>${escapeHtml(result.selection_reason)}</p>
        ${table(['Исходные данные', 'Значение'], technicalRows(scenario, option.gis_assessment))}
        <p>Балл погодного классификатора для выбранного ветра: ${formatNumber(sector.baseline_risk * 100)} → ${formatNumber(sector.risk * 100)} из 100. Это показатель модели для сравнения сценариев.</p>
        <p>Рельеф и почвы используются для справочной оценки места. Расчёт ветра зависит от положения полос, направления и скорости ветра, высоты и проницаемости насаждений.</p>
      </details>
    </section>
  </main>
</body></html>`;
}
