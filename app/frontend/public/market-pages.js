import {
  back, badge, button, callout, canStartCheck, claimLabel, date, empty, escape as e, heading, icon, link, money,
  number, option, options, percent, safeUrl, salaryText, selectControl, status,
} from './ui.js';
import { fill, histogram } from './overview.js';

const vacancyStatuses = [
  ['active','Активные'], ['','Все статусы'], ['stale','Устаревшие'], ['archived','Архивные'],
];
const vacancySorts = [
  ['newest','Сначала новые'], ['match','По совпадению'], ['verified','По проверкам'], ['salary','По зарплате'],
];

function select(label, attribute, choices) {
  return `<label class="form-field"><span>${e(label)}</span>${selectControl(attribute,choices)}</label>`;
}

function marketFilters({ data, mode }) {
  const { region, format } = data.profile;
  return [
    select('Регион','data-setting="region"',options(data.regions,region)),
    select('Формат работы','data-setting="format"',options(data.formats,format)),
    data.snapshot.mode === 'demo' ? select('Источник данных','data-market-mode',option('demo',mode,'Демонстрационные') + option('live',mode,'Реальные')) : '',
  ].join('');
}

function sourceUnavailable(demo) {
  return empty(
    'Источник вакансий недоступен',
    'Свежая выборка вакансий пока недоступна.',
    demo ? button('Показать демоданные','use-demo','primary') : '',
    'brief',
  );
}

function salaryContext(salary) {
  return [
    salary.period === 'month' ? 'в месяц' : 'период не указан',
    salary.tax === 'gross' ? 'до налогов' : salary.tax === 'net' ? 'на руки' : 'налоговый режим не указан',
    !salary.currency && 'валюта не указана',
  ].filter(Boolean).join(' · ');
}

function salaryPanel(market) {
  const { salary, source } = market;
  const offers = market.jobs.filter(job => job.status === 'active' && job.salary).slice(0,5);
  const offerList = offers.length ? `<details class="source-details">
    <summary>Вакансии с зарплатой</summary>
    <ul class="row-list offer-list">${offers.map(job => `<li class="list-row"><a href="#/vacancies/${e(job.id)}">${e(job.title)}</a><div><strong>${e(salaryText(job.salary))}</strong><small>${salaryContext(job.salary)}</small></div></li>`).join('')}</ul>
  </details>` : '';
  if (salary.median == null && source.mode === 'live') {
    const published = salary.published;
    return `<section class="market-salary">
      <h2>Зарплатные предложения</h2>
      ${published ? `
        <div class="market-number"><strong>${money(published.median)}</strong><span>медиана середин опубликованных вилок</span></div>
        <p>От ${money(published.min)} до ${money(published.max)} · ${number(published.count)} из ${number(market.active)} вакансий</p>
        ${salaryContext(published) ? `<p class="market-pay-meta">${salaryContext(published)}</p>` : ''}
      ` : offers.length ? '<p>Работодатели указали отдельные суммы. Их можно посмотреть в объявлениях.</p>'
        : '<p>В этих вакансиях работодатели пока не указали зарплату.</p>'}
      ${offerList}
    </section>`;
  }
  const reasons = [
    ['Вакансий с указанной зарплатой',salary.salary],
    ['Пригодных вилок',salary.eligible],
    ['Без зарплаты',salary.missing],
    ['Только одна граница вилки',salary.oneSided],
    ['Несопоставимые или неуказанные условия оплаты',salary.incompatible],
  ];
  const accounting = salary.tax === 'gross' ? 'до налогов' : 'на руки';
  const notEnough = salary.total > 0 && salary.salary === 0;
  return `<section class="market-salary">
    <h2>Зарплатные предложения</h2>
    ${salary.median == null ? notEnough
      ? callout('Работодатели не указали зарплаты','В этой выборке есть вакансии, но ни в одной нет опубликованной суммы.')
      : `<p class="market-salary-empty"><strong>Недостаточно данных</strong> Для расчёта нужна выборка из ${number(salary.minimum)} вилок. Сейчас их ${number(salary.eligible)}.</p>`
      : `<div class="market-number"><strong>${money(salary.median)}</strong><span>медиана середин вилок</span></div>
        <p>Половина середин вилок — в диапазоне <span class="market-range">${money(salary.lower)} — ${money(salary.upper)}</span>.</p>
        ${histogram(salary)}`}
    <p class="market-pay-meta">${e(salary.currency)} · в месяц · ${accounting} · ${number(salary.eligible)} вилок в расчёте</p>
    <details class="source-details">
      <summary>Из чего собрана выборка</summary>
      <dl class="sample-counts">${reasons.map(([label,value]) => `<div><dt>${label}</dt><dd>${number(value)}</dd></div>`).join('')}</dl>
      <p class="muted">${date(source.from)} — ${date(source.date)}</p>
    </details>
    ${salary.median == null ? offerList : ''}
  </section>`;
}

function frequencyPanel(market) {
  const { active, requirements } = market;
  return `<section class="frequency-panel">
    <h2>${market.source?.mode === 'live' ? 'Частые навыки в вакансиях' : 'Частые требования'}</h2>
    ${requirements.length ? `<ul class="frequency-list">${requirements.slice(0,8).map(item => `<li>
      <div><span>${e(item.skill)}</span><strong>${number(item.count)} <span>из ${number(active)}</span></strong></div>
      <span class="bar-track" aria-hidden="true">${fill(item.count / active * 100)}</span>
      </li>`).join('')}</ul>` : '<p class="muted">В выборке пока нет требований.</p>'}
    ${link('Смотреть вакансии','#/vacancies','quiet')}
  </section>`;
}

function comparison({ data, role, compareRole, compare, market }) {
  const other = data.roles.find(item => item.id === compareRole);
  const choices = option('',compareRole,'Выбрать роль') + data.roles.filter(item => item.id !== role.id).map(item => option(item.id,compareRole,item.name)).join('');
  const statistics = ({ salary }) => salary.median == null ? salary.published : { ...salary, count:salary.eligible };
  const left = statistics(market);
  const right = compare ? statistics(compare) : null;
  const different = left && right && (compare.source?.mode !== market.source?.mode ||
    ['currency','tax','period'].some(key => left[key] !== right[key]));
  const row = (name, result, stats) => `<tr>
    <th scope="row">${e(name)}<small>${date(result.source?.date)}</small></th>
    <td><strong>${stats ? money(stats.median) : 'Нет двусторонних вилок'}</strong>
      <small>${stats ? `${number(stats.count)} вилок · ${salaryContext(stats)}` : `${number(result.salary.salary)} объявлений с зарплатой`}</small></td>
  </tr>`;
  return `<section class="comparison">
    <header class="section-head"><div><h2>Сравнить роли</h2><p>Регион, формат и режим данных одинаковы для обеих ролей.</p></div>${select('Вторая роль','data-compare-role',choices)}</header>
    ${other && compare ? `<table class="market-comparison">
      <thead><tr><th scope="col">Роль</th><th scope="col">Медиана середин вилок</th></tr></thead>
      <tbody>${row(role.name,market,left)}${row(other.name,compare,right)}</tbody>
    </table>` : ''}
    ${other && different ? callout('Условия оплаты различаются','Сравни условия, указанные рядом с каждой суммой.') : ''}
  </section>`;
}

export function marketPage(state) {
  const { market, role } = state;
  if (!role) return empty('Выбери роль','Покажем вакансии и предложения зарплат по твоей роли.',link('Каталог ролей','#/roles','primary'),'chart');
  const { active, stale, archived, source, status: marketStatus } = market;
  const { region,format } = state.data.profile;
  return `<div class="market-page">
    ${heading('Обзор рынка',role.name,link('Сменить роль','#/roles','quiet'))}
    <details class="market-filter-disclosure filter-disclosure" data-filter-group="market"${state.marketFiltersOpen ? ' open' : ''}>
      <summary>Условия выборки <span>${e(region)} · ${e(format)}</span></summary>
      <div class="filters market-filters">${marketFilters(state)}</div>
    </details>
    ${marketStatus === 'source-unavailable' ? sourceUnavailable(state.data.snapshot.mode === 'demo') : `
      ${source.stale ? callout('Выборка устарела','Открой список вакансий, чтобы посмотреть последний снимок.','amber','warning') : ''}
      ${marketStatus === 'empty' ? empty('Активных вакансий нет',source.stale ? '' : 'В этом регионе и формате выборка пуста. Измени условия поиска.',link('Открыть вакансии','#/vacancies','quiet')) : `<div class="market-insights">${salaryPanel(market)}${frequencyPanel(market)}</div>`}
      <footer class="market-snapshot">
        <p>${source.mode === 'demo' ? 'Демо · ' : ''}Обновлено ${date(source.date)}</p>
        <p>Активных: <strong>${number(active)}</strong> · устаревших: <strong>${number(stale)}</strong> · архивных: <strong>${number(archived)}</strong></p>
      </footer>
      ${comparison(state)}`}
  </div>`;
}

function filteredJobs(jobs, filters) {
  const query = filters.search.toLocaleLowerCase('ru').trim();
  const matches = jobs.filter(job =>
    (!filters.status || job.status === filters.status) &&
    (!filters.level || job.level === filters.level) &&
    (!query || [job.title,job.company,job.region,job.format,...(job.listedSkills ?? []),...(job.descriptionSkills ?? [])].some(value => value?.toLocaleLowerCase('ru').includes(query))));
  const published = (a,b) => (b.published ?? '').localeCompare(a.published ?? '');
  const salaryValue = job => job.salary?.currency === 'RUB' ? job.salary.min ?? job.salary.max ?? -1 : -1;
  const ranking = {
    newest:published, match:(a,b) => (vacancyScore(b,'profile') ?? -1) - (vacancyScore(a,'profile') ?? -1),
    verified:(a,b) => (vacancyScore(b,'verified') ?? -1) - (vacancyScore(a,'verified') ?? -1),
    salary:(a,b) => salaryValue(b) - salaryValue(a),
  };
  return matches.sort((a,b) => (ranking[filters.sort] ?? published)(a,b) || published(a,b));
}

export function vacancyResults({ market, alternativeMarket, vacancyFilters, data }) {
  if (market.status === 'source-unavailable') return `<div class="card">${sourceUnavailable(data.snapshot.mode === 'demo')}</div>`;
  const jobs = filteredJobs(market.jobs,vacancyFilters);
  const source = market.source;
  const metrics = `<div class="vacancy-results-head"><strong role="status">Найдено: ${number(jobs.length)}</strong>
    <p>${source.mode === 'demo' ? 'Демо · ' : ''}Обновлено ${date(source.date)}</p></div>`
    + (source.stale ? callout('Выборка устарела','В фильтре «Статус» выбери «Устаревшие», чтобы открыть последний снимок.','amber','warning') : '');
  if (!jobs.length) {
    const hasFilters = market.filters.region !== data.regions[0] || market.filters.format !== data.formats[0]
      || vacancyFilters.search.trim() || vacancyFilters.level || vacancyFilters.status !== 'active';
    const reset = hasFilters ? button('Сбросить фильтры','reset-vacancy-filters') : '';
    const alternatives = alternativeMarket?.status === 'ready' && vacancyFilters.status === 'active'
      ? filteredJobs(alternativeMarket.jobs,vacancyFilters) : [];
    const formatMissing = market.filters.format !== data.formats[0] && alternatives.some(job => !job.format);
    const description = formatMissing ? 'В части объявлений формат работы не указан.'
      : hasFilters ? 'Попробуй убрать ограничения или изменить поисковый запрос.' : 'В текущей выборке по этой роли нет активных вакансий.';
    return metrics + `<div class="card">${empty('По этим условиям вакансий нет',description,reset)}</div>`
      + (alternatives.length ? `<section class="vacancy-alternatives" aria-labelledby="vacancy-alternatives-title">
        <h2 id="vacancy-alternatives-title">Вакансии без фильтров по региону и формату</h2>
        ${vacancyBoard(alternatives,vacancyFilters.sort,'Вакансии без фильтров по региону и формату')}
      </section>` : '');
  }
  return metrics + vacancyBoard(jobs,vacancyFilters.sort,'Найденные вакансии');
}

const vacancyScore = (job, key) => job.skillCoverage?.[key] ?? job.match[key];

function vacancyBoard(jobs, sort, label) {
  const scoreKey = sort === 'verified' ? 'verified' : 'profile';
  const scoreLabel = scoreKey === 'verified' ? 'По проверкам' : 'По профилю';
  const showScore = jobs.some(job => vacancyScore(job,scoreKey) != null);
  return `<div class="vacancy-board card${showScore ? ' has-score' : ''}">
    <div class="vacancy-column-head vacancy-columns" aria-hidden="true">
      <span>Вакансия</span><span>Зарплата</span>${showScore ? `<span>${scoreLabel}</span>` : ''}
    </div>
    <ol class="vacancy-list" role="list" aria-label="${e(label)}">${jobs.map(job => vacancyRow(job,showScore ? vacancyScore(job,scoreKey) : null,scoreLabel)).join('')}</ol>
  </div>`;
}

function vacancyRow(job, score, scoreLabel) {
  const conditions = [job.company,job.region,job.format].filter(Boolean).map(e).join(' · ');
  return `<li class="vacancy-list-item">
    <a class="vacancy-row vacancy-columns" href="#/vacancies/${e(job.id)}">
      <div class="vacancy-row-identity">
        <h2>${e(job.title)}</h2>
        <p>${conditions}</p>
        ${job.status !== 'active' ? `<div class="vacancy-row-states">${badge(...status(job.status))}</div>` : ''}
      </div>
      <div class="vacancy-row-pay">${job.salary ? `<strong>${e(salaryText(job.salary))}</strong>` : '<span class="muted">Зарплата не указана</span>'}</div>
      ${score == null ? '' : `<div class="vacancy-row-score"><span class="vacancy-row-label">${scoreLabel}</span><strong>${percent(score)}</strong></div>`}
    </a>
  </li>`;
}

export function vacanciesPage(state) {
  const { role, data, vacancyFilters:filters } = state;
  if (!role) return empty('Выбери роль','Каталог вакансий подстраивается под специализацию.',link('Каталог ролей','#/roles','primary'),'brief');
  const filterContext = `${data.profile.region} · ${data.profile.format}`;
  return `<div class="vacancies-page">
    ${heading('Вакансии',role.name,link('Сменить роль','#/roles','quiet'))}
    <section class="vacancy-filter-panel" aria-label="Фильтры вакансий">
      <div class="vacancy-query">
        <label class="form-field vacancy-search"><span>Поиск по вакансиям</span><span class="input-icon">${icon('search',18)}<input type="search" data-vacancy-filter="search" value="${e(filters.search)}" placeholder="Должность, компания" autocomplete="off"></span></label>
        ${select('Сортировка','data-vacancy-filter="sort"',vacancySorts.map(([id,name]) =>
          option(id,filters.sort,id === 'match' && data.snapshot.mode === 'live' ? 'По навыкам из профиля' : name)).join(''))}
      </div>
      <details class="vacancy-more-filters filter-disclosure" data-filter-group="vacancy"${state.vacancyFiltersOpen ? ' open' : ''}>
        <summary>Фильтры <span class="vacancy-filter-context">${e(filterContext)}</span></summary>
        <div class="vacancy-extra-fields">
          ${select('Уровень','data-vacancy-filter="level"',option('',filters.level,'Любой уровень') + options(data.levels,filters.level))}
          ${select('Статус','data-vacancy-filter="status"',vacancyStatuses.map(([id,name]) => option(id,filters.status,name)).join(''))}
          ${marketFilters(state)}
        </div>
      </details>
    </section>
    <div id="vacancy-results">${vacancyResults(state)}</div>
  </div>`;
}

function reportScore(label, value, description, tone) {
  return `<div class="report-score">
    <dt>${label}</dt><dd><strong>${percent(value)}</strong><p>${description}</p>
    ${value == null ? '' : `<span class="bar-track" aria-hidden="true">${fill(value,tone)}</span>`}</dd>
  </div>`;
}

function condition(label, value, result) {
  const [text, tone] = result;
  return `<div><dt>${label}</dt><dd><strong>${e(value)}</strong><span class="report-condition ${tone}">${text}</span></dd></div>`;
}

function workplace(job, { data }) {
  const { region, format } = data.profile;
  const compare = (own,actual,defaultValue) => !own || !actual
    ? ['Неизвестно','neutral'] : own === defaultValue || own === actual ? ['Подходит','mint'] : ['Не совпадает','amber'];
  return `<section class="report-context-section">
    <h2>Условия вакансии</h2>
    <dl class="report-facts">
      ${condition('Местоположение',job.region || 'Не указано',job.format === 'Удалённо' ? ['Неизвестно','neutral'] : compare(region,job.region,data.regions[0]))}
      ${condition('Формат работы',job.format || 'Не указан',compare(format,job.format,data.formats[0]))}
      ${condition('Язык',job.language ?? 'Не указан',['Неизвестно','neutral'])}
      ${condition('Разрешение на работу',job.authorization ?? 'Не указано',['Неизвестно','neutral'])}
    </dl>
    ${link('Изменить условия поиска','#/roles','quiet')}
  </section>`;
}

function requirement(row, state, job) {
  const hasOutcome = row.checked.length > 0;
  const jobIsRelevant = job.status === 'active' && state.role?.id === job.roleId;
  const unknown = !row.declared && !hasOutcome;
  const canAsk = jobIsRelevant && !unknown && row.mandatory && row.profileShare < 1 && state.data.knowledgeMode === 'rag';
  const check = state.data.checks.find(item => item.roleId === job.roleId && item.skillId === row.id && item.topic === row.topic);
  const live = state.data.claimScale === 'binary';
  const testId = live ? row.id : check?.id;
  const canStart = jobIsRelevant && testId && row.checkedShare < 1 && canStartCheck(state.data,{skillId:row.id});
  const assessment = [
    row.declared && 'Заявлено',
    hasOutcome && (row.verified > 0 ? 'Есть проверенная часть' : 'Пока не подтверждено'),
  ].filter(Boolean).join(' · ') || 'Неизвестно';
  return `<li class="report-requirement">
    <div class="report-requirement-title"><h3>${e(row.skill)}</h3><span>${row.mandatory ? 'Обязательно' : 'Желательно'}</span></div>
    <div class="report-requirement-proof">
      <strong class="${row.verified > 0 ? 'has-evidence' : ''}">${assessment}</strong>
      ${hasOutcome ? `<ul class="report-evidence">${row.checked.map(item => `<li>${e(item.scope)} · ${number(item.correct)}/${number(item.total)} <small>${date(item.date)} · ${e(item.source)} · ${e(item.version)}</small></li>`).join('')}</ul>` : ''}
      <details class="source-details"><summary>Фрагмент объявления</summary><blockquote>${e(row.text)}</blockquote></details>
      ${canAsk ? `<details class="source-details report-next-step" data-next-step="${e(row.id)}">
        <summary>Как подтянуть<span class="sr-only"> ${e(row.skill)}</span></summary>
        <div data-next-step-result tabindex="-1"></div>
      </details>` : ''}
      ${unknown && jobIsRelevant ? link('Уточнить опыт','#/skills','quiet') : ''}
      ${canStart ? `<button type="button" class="button quiet" data-action="${live ? 'generate-check' : 'start-check'}"
        data-value="${e(testId)}" data-return-to="#/vacancies/${e(job.id)}">Начать тест</button>` : ''}
    </div>
  </li>`;
}

export function nextStepContent(step) {
  if (step.state === 'loading') return '<p class="muted" role="status">Ищем подходящий материал…</p>';
  if (step.state === 'unavailable') return `<p class="muted" role="status">Совет временно недоступен.</p>
    ${button('Повторить','retry-next-step','quiet')}`;
  if (step.state === 'unknown') return '<p role="status">Уточни опыт в карте навыков, чтобы сравнить его с требованием.</p>';
  if (step.state === 'not-applicable') return '<p role="status">Для этого требования совет сейчас не нужен.</p>';
  if (step.state !== 'ready') return '<p role="status">По этой теме пока нет подходящего материала.</p>';
  return citedExplanation({
    state:'ready', sections:[{text:step.text,citationIds:step.sources.map(source => source.id)}], sources:step.sources,
  });
}

function citedExplanation(explanation) {
  if (explanation?.state === 'loading') return '<p class="muted" role="status">Загружаем объяснение…</p>';
  if (!explanation || explanation.state === 'unavailable') {
    return callout('Текстовое объяснение недоступно','Оценка и исходные фрагменты требований доступны на этой странице.');
  }
  const sources = new Set((explanation.sources ?? []).map(source => source.id));
  const sections = explanation.state === 'ready' ? (explanation.sections ?? []).filter(section =>
    section.text && section.citationIds?.length && section.citationIds.every(id => sources.has(id))) : [];
  if (!sections.length) return callout('Недостаточно данных','В доступных материалах не нашлось достаточного основания для объяснения.');
  return `<div class="report-explanations">${sections.map(section => `<p>${e(section.text.replace(/ ?\[D\d+\]/g,''))}</p>`).join('')}</div>`;
}

function reportCoverage(coverage) {
  const confirmed = coverage.confirmed.length;
  return `<dl class="report-scores report-scores-standalone">
    ${reportScore('По профилю',coverage.profile,`${confirmed + coverage.known.length} из ${coverage.total} навыков`,'mint')}
    ${reportScore('Подтверждено',coverage.verified,`${confirmed} из ${coverage.total} навыков`,'lilac')}
  </dl>
  <div class="report-skill-groups">${[
    ['confirmed','Подтверждено тестом'], ['known','Знаю'], ['unknown','Не знаю'],
  ].map(([group,label]) => `<section class="report-skill-group ${group}">
    <h3>${label}</h3>
    ${coverage[group].length ? `<ul>${coverage[group].map(skill => `<li>${e(skill)}</li>`).join('')}</ul>`
      : '<p class="muted">Нет навыков</p>'}
  </section>`).join('')}</div>`;
}

export function vacancyPage(state) {
  const { job } = state;
  const { match } = job;
  const sourceUrl = safeUrl(job.url);
  const vacancyMode = job.mode === 'live' ? 'Реальная вакансия' : 'Демо-вакансия';
  const profileAction = state.role?.id === job.roleId
    ? link('Открыть карту навыков','#/skills','quiet')
    : link('Выбрать роль','#/roles','quiet');
  return `<article class="vacancy-report">
    ${back('Все вакансии','#/vacancies')}
    <header class="report-heading">
      <div class="report-identity">
        <p class="report-kicker">${vacancyMode}<span> · ${status(job.status)[0]}</span></p>
        <h1>${e(job.title)}</h1>
        <p class="report-meta">${[job.company,job.level,job.region,job.format].filter(Boolean).map(e).join(' · ')}</p>
      </div>
      <div class="report-offer">
        <strong>${e(salaryText(job.salary))}</strong>
        ${job.salary ? `<small>${salaryContext(job.salary)}</small>` : ''}
        ${link('Подготовить письмо',`#/vacancies/${job.id}/letter`,'secondary')}
      </div>
    </header>
    ${job.status === 'stale' ? callout('Данные могли устареть','Сведения об этой вакансии получены из предыдущего снимка.','amber','warning') : ''}
    <section class="report-match" aria-labelledby="vacancy-match">
      <h2 id="vacancy-match">Совпадение с требованиями</h2>
      ${job.skillCoverage ? reportCoverage(job.skillCoverage) : job.mode === 'live' && !match.rows.length
        ? `<div class="report-missing"><p>${state.role?.id === job.roleId
          ? 'Для расчёта пока не хватает данных о навыках в вакансии.' : 'Выбери роль вакансии, чтобы сравнить навыки.'}</p>
          ${state.role?.id === job.roleId ? '' : profileAction}</div>` : `
      ${match.profile == null ? `<div class="report-missing"><div><strong>Недостаточно данных о навыках</strong><p>Добавь навыки для этой роли или пройди проверку.</p></div>${profileAction}</div>` : ''}
      <div class="report-match-panel">
        <dl class="report-scores">
          ${reportScore('По профилю',match.profile,'Заявлено и проверено','mint')}
          ${reportScore('Проверено',match.verified,'По темам проверок','lilac')}
        </dl>
        <div class="report-match-notes">
          ${match.gaps.length ? `<p class="report-gap"><strong>Пробелы в обязательных навыках</strong><span>${e(match.gaps.join(', '))}</span></p>` : ''}
          ${match.unknown.length ? `<p class="report-unknown">Неизвестно: ${e(match.unknown.join(', '))}</p>` : ''}
        </div>
      </div>
      `}
    </section>
    <div class="report-content">
      <div class="report-findings">
        ${job.skillCoverage ? '' : `<section>
          <h2>Требования к навыкам</h2>
          ${match.rows.length ? `<ul class="report-requirements">${match.rows.map(row => requirement(row,state,job)).join('')}</ul>`
            : job.listedSkills?.length ? `<ul class="vacancy-listed-skills">${job.listedSkills.map(skill=>`<li>${e(skill)}</li>`).join('')}</ul>`
            : '<p>В объявлении нет отдельного списка навыков.</p>'}
          ${job.descriptionSkills?.length ? `<h3>Также упомянуты в описании</h3><ul class="vacancy-listed-skills">${job.descriptionSkills.map(skill=>`<li>${e(skill)}</li>`).join('')}</ul>` : ''}
        </section>`}
        ${job.hasDescription ? `<details class="source-details" data-job-description="${e(job.id)}">
          <summary>Полное описание</summary>
          <div data-description-result aria-live="polite"></div>
        </details>` : ''}
        ${job.mode === 'live' && !match.rows.length ? '' : `<section class="report-why">
          <div class="report-subhead"><h2>Почему такой результат</h2>${job.explanation?.mode === 'demo' ? '<small>Демо-разбор</small>' : ''}</div>
          ${citedExplanation(job.explanation)}
        </section>`}
      </div>
      <aside class="report-context" aria-label="Сведения о вакансии">
        ${workplace(job,state)}
        <section class="report-context-section">
          <h2>О вакансии</h2>
          ${job.summary ? `<p>${e(job.summary)}</p>` : ''}
          <dl class="report-facts">
            <div><dt>Опубликовано</dt><dd>${date(job.published)}</dd></div>
          </dl>
          ${sourceUrl ? link('Открыть вакансию',sourceUrl,'quiet') : ''}
        </section>
      </aside>
    </div>
  </article>`;
}

export function letterFacts({ data, role, job }) {
  if (role?.id !== job.roleId) return [];
  const { claims, evidence } = data.profile;
  return [
    ...role.skillIds.filter(id => Number.isInteger(claims[id])).map(id => ({
      id:`claim:${id}`, title:data.skills[id].name, detail:claimLabel(data,claims[id]), type:'Заявлено', tone:'blue',
    })),
    ...evidence.filter(item => item.correct > 0).map(item => ({
      id:`evidence:${item.id}`, title:item.scope, detail:`${item.correct} из ${item.total} правильных ответов`, type:'Проверенная тема', tone:'mint',
    })),
  ];
}

export function letterPage(state) {
  const { job, letterText, selectedFacts = [] } = state;
  const facts = letterFacts(state);
  const groups = [
    { title:'Заявленный опыт', items:facts.filter(fact => fact.id.startsWith('claim:')) },
    { title:'Проверенные темы', items:facts.filter(fact => fact.id.startsWith('evidence:')) },
  ];
  return `<div class="letter-page">
    ${back('К вакансии',`#/vacancies/${job.id}`)}
    ${heading('Письмо работодателю',`${job.title} · ${job.company}${job.mode === 'demo' ? ' · Демовакансия' : ''}`)}
    <div class="letter-grid">
      <section class="letter-section" aria-labelledby="letter-facts-title">
        <h2 id="letter-facts-title">Что включить в письмо</h2>
        ${facts.length ? `<p>Выбери подходящий опыт и результаты проверок.</p>${groups.filter(group => group.items.length).map(group => `
          <fieldset class="letter-fact-group"><legend>${group.title}</legend>${group.items.map(fact => `
            <label class="letter-choice">
              <input type="checkbox" data-letter-fact value="${e(fact.id)}"${selectedFacts.includes(fact.id) ? ' checked' : ''}>
              <span><strong>${e(fact.title)}</strong><small>${e(fact.detail)}</small></span>
            </label>`).join('')}</fieldset>`).join('')}` : '<p>Для этой роли в профиле нет фактов. Можно собрать базовое письмо.</p>'}
        <div class="letter-actions">${button(letterText == null ? 'Создать черновик' : 'Обновить черновик','generate-letter','primary')}</div>
      </section>
      <section class="letter-section letter-writing" aria-labelledby="letter-text-title">
        <h2 id="letter-text-title"><label for="letter-text">Текст письма</label></h2>
        <p id="letter-text-hint">Проверь и отредактируй черновик перед копированием.</p>
        <textarea id="letter-text" data-letter-text rows="11" aria-describedby="letter-text-hint" placeholder="Здесь появится черновик. Можно также написать письмо самостоятельно.">${e(letterText)}</textarea>
        <div class="letter-actions">${button('Скопировать письмо','copy-letter')}</div>
      </section>
    </div>
  </div>`;
}
