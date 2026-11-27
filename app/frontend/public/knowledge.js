import { button, escape as e, heading, link } from './ui.js';

const examples = ['Что подтверждает короткая проверка?', 'Как считается совпадение с вакансией?', 'Как считается медиана зарплат?'];

function renderAnswer({ answer, waiting, error }, demo) {
  if (waiting) return '<div class="knowledge-answer knowledge-loading" role="status"><span class="loader" aria-hidden="true"></span>Ищем ответ…</div>';
  if (error) return `<section class="knowledge-answer knowledge-error" role="alert"><h2>Ответ недоступен</h2><p>${e(error)}</p></section>`;
  if (!answer) return '';
  const { answer:text, vacancies, editorTarget } = answer;
  return `<section class="knowledge-answer" aria-labelledby="knowledge-answer-title">
    <div class="knowledge-answer-heading"><h2 id="knowledge-answer-title">Ответ по базе</h2>${demo ? '<span class="muted">Демо</span>' : ''}</div>
    <p class="knowledge-answer-text" role="status">${e(text.replace(/ ?\[D\d+\]/g,''))}</p>
    ${vacancies?.length ? `<ul class="row-list">${vacancies.map(job => `<li class="list-row">
      <div><strong>${link(job.title,`#/vacancies/${encodeURIComponent(job.id)}`,'quiet')}</strong>
      <p>${e(job.company)} · ${job.confirmed} из ${job.total} · ${e(job.skills.join(', '))}</p></div>
      <strong>${job.percent}%</strong></li>`).join('')}</ul>` : ''}
    ${editorTarget ? link('К карте навыков','#/skills','quiet') : ''}
  </section>`;
}

export function knowledgePage(state) {
  const knowledge = state.knowledge;
  const demo = state.data.knowledgeMode !== 'rag';
  return `${heading('База знаний','Задай вопрос о карте навыков, проверках или показателях рынка.')}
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
