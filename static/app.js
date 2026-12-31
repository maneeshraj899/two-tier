document.querySelectorAll('form[data-confirm]').forEach((form) => {
  form.addEventListener('submit', (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});

document.querySelectorAll('.toggle-password').forEach((button) => {
  button.addEventListener('click', () => {
    const input = button.parentElement.querySelector('input');
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    button.textContent = show ? 'Hide' : 'Show';
  });
});

const meter = document.querySelector('.strength span');
if (meter) {
  document.querySelector('input[data-password]').addEventListener('input', (event) => {
    const value = event.target.value;
    const score = [value.length >= 8, value.length >= 12, /[a-z]/.test(value) && /[A-Z]/.test(value),
      /\d/.test(value), /[^A-Za-z0-9]/.test(value)].filter(Boolean).length;
    meter.style.width = `${score * 20}%`;
    meter.style.background = score < 3 ? '#d6345b' : score < 4 ? '#e3a008' : '#128a5f';
  });
}

document.querySelectorAll('textarea[data-counter]').forEach((textarea) => {
  const counter = document.getElementById(textarea.dataset.counter);
  const update = () => { counter.textContent = `${textarea.value.length} / ${textarea.maxLength}`; };
  textarea.addEventListener('input', update);
  update();
});

// Counts down the self-delete window; the server enforces the real limit.
document.querySelectorAll('[data-seconds-left]').forEach((actions) => {
  const deadline = Date.now() + Number(actions.dataset.secondsLeft) * 1000;
  const label = actions.querySelector('.countdown');
  const tick = () => {
    const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    label.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left to delete`;
    if (left === 0) {
      actions.remove();
      clearInterval(timer);
    }
  };
  const timer = setInterval(tick, 1000);
  tick();
});

document.querySelectorAll('input[data-filter]').forEach((input) => {
  const rows = document.querySelectorAll(input.dataset.filter);
  input.addEventListener('input', () => {
    const term = input.value.trim().toLowerCase();
    rows.forEach((row) => { row.hidden = !row.textContent.toLowerCase().includes(term); });
  });
});
