import { button, escape as e, heading, link, safeUrl } from './ui.js';

const examples = ['Что подтверждает короткая проверка?', 'Как считается совпадение с вакансией?', 'Как считается медиана зарплат?'];
const origins = {
  rag:'RAG · ответ по источникам',
  model:'Ответ модели без базы знаний',
  data:'Расчёт по данным приложения',
};
const sourceCode = /^(?:[DWM]\d+|D[VEQS]-[a-z0-9-]+)$/i;

function citedText(text, sources) {
  const allowed = new Map((sources ?? []).map(source => [source.id.toLowerCase(), source.id]));
  return text.replace(/ ?\[([^\]\n]+)\]/g, (mark, ids) => {
    const codes = ids.split(/[\s,;]+/).filter(Boolean);
    if (!codes.length) return mark;
    if (!codes.every(id => sourceCode.test(id))) return mark;
    const confirmed = codes.map(id => allowed.get(id.toLowerCase())).filter(Boolean);
    return confirmed.length ? `${mark.startsWith(' ') ? ' ' : ''}[${confirmed.join(', ')}]` : '';
  });
}

function answerSources(sources) {
  if (!sources?.length) return '';
  return `<details class="source-details knowledge-sources" open>
    <summary>Источники · ${sources.length}</summary>
    <ol>${sources.map(source => {
      const url = safeUrl(source.url);
      const title = e(sourceCode.test(source.id) ? `${source.id} · ${source.title}` : source.title);
      const origin = [source.doc,source.section].filter(Boolean).map(e).join(' · ');
      return `<li>${url ? `<a class="text-link" href="${e(url)}" target="_blank" rel="noopener noreferrer">${title}</a>` : `<strong>${title}</strong>`}
        ${origin || source.fragment ? `<details class="knowledge-source-fragment">
          <summary>Фрагмент источника</summary>
          ${origin ? `<p class="muted">${origin}</p>` : ''}
          ${source.fragment ? `<p>${e(source.fragment)}</p>` : ''}
        </details>` : ''}
      </li>`;
    }).join('')}</ol>
  </details>`;
}

function renderAnswer({ answer, waiting, error }, demo) {
  if (waiting) return '<div class="knowledge-answer knowledge-loading" role="status"><span class="loader" aria-hidden="true"></span>Ищем ответ…</div>';
  if (error) return `<section class="knowledge-answer knowledge-error" role="alert"><h2>Ответ недоступен</h2><p>${e(error)}</p></section>`;
  if (!answer) return '';
  const { answer:text, answerMode, sources, vacancies, skillId } = answer;
  return `<section class="knowledge-answer" aria-labelledby="knowledge-answer-title">
    <div class="knowledge-answer-heading"><h2 id="knowledge-answer-title">Ответ</h2>
      ${demo ? '<span class="muted">Демо</span>' : `<span class="muted">${e(origins[answerMode])}</span>`}</div>
    <p class="knowledge-answer-text" role="status">${e(citedText(text, sources))}</p>
    ${vacancies?.length ? `<ul class="row-list">${vacancies.map(job => `<li class="list-row">
      <div><strong>${link(job.title,`#/vacancies/${encodeURIComponent(job.id)}`,'quiet')}</strong>
      <p>${e(job.company)} · ${job.confirmed} из ${job.total} · ${e(job.skills.join(', '))}</p></div>
      <strong>${job.percent}%</strong></li>`).join('')}</ul>` : ''}
    ${skillId ? link('К карте навыков','#/skills','quiet') : ''}
    ${answerSources(sources)}
  </section>`;
}

export function knowledgePage(state) {
  const knowledge = state.knowledge;
  const demo = state.data.knowledgeMode !== 'rag';
  return `${heading('База знаний','Задай вопрос. В ответе видно, использовала ли модель материалы базы знаний.')}
  <div class="knowledge-workspace has-examples">
    <form id="knowledge-form" aria-label="Вопрос базе знаний">
      <label class="form-field">Твой вопрос<textarea name="question" rows="3" maxlength="600" required placeholder="Введи вопрос">${e(knowledge.question)}</textarea></label>
      <button type="submit" class="button primary"${knowledge.waiting ? ' disabled' : ''}>Спросить</button>
    </form>
    <section class="knowledge-examples" aria-labelledby="knowledge-examples-title">
      <h2 id="knowledge-examples-title">Примеры вопросов</h2>
      ${demo ? '<p>В демо для этих вопросов есть готовые ответы.</p>' : ''}
      <ul>${(demo ? examples : [
        'Какие навыки нужны на Middle Backend?',
        'Составь вопросы для проверки навыка Python',
        'Подбери вакансии под меня',
      ]).map(example => `<li>${button(example,'knowledge-example','quiet',example)}</li>`).join('')}</ul>
    </section>
    ${renderAnswer(knowledge,demo)}
  </div>`;
}
