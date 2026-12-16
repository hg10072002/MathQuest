/*
   MathQuest - login / register / logout / dashboard / profile
   Works by double-clicking this file. No server or database needed.

   HOW IT STORES DATA: in the browser's localStorage (for now).
   When the MySQL database is ready, every function in the
   "DATA LAYER" section below is the only part that must change:
   swap each one for a fetch() call to your backend.
   */

const TOPICS = [
  'Whole Numbers and Basic Operations',
  'Fractions, Decimals and Percentages',
  'Money',
  'Time and Measurement',
  'Space',
  'Coordinates, Ratio and Proportion',
  'Data Handling',
  'Probability'
];
const PASS_MARK = 70;

/*  DATA LAYER (replace with backend later) */
const db = {
  users()        { return JSON.parse(localStorage.getItem('mq_users') || '[]'); },
  saveUsers(u)   { localStorage.setItem('mq_users', JSON.stringify(u)); },
  sessionId()    { return localStorage.getItem('mq_session'); },
  setSession(id) { id ? localStorage.setItem('mq_session', id) : localStorage.removeItem('mq_session'); },
  currentUser()  { return this.users().find(u => u.id === this.sessionId()) || null; }
};

// Simple password hashing so passwords are not saved as plain text.
// (A real backend should use password_hash() / bcrypt instead.)
async function hashPassword(pw) {
  const data = new TextEncoder().encode(pw);
  const buf = await crypto.subtle.digest('SHA-256', data);
  return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
}

/*  Small helpers  */
const $ = id => document.getElementById(id);
const VIEWS = ['login', 'register', 'dashboard', 'profile'];

function showMsg(boxId, text, type) {
  $(boxId).innerHTML = text ? `<div class="alert alert-${type}"></div>` : '';
  if (text) $(boxId).firstChild.textContent = text;   // textContent = safe from HTML injection
}
function showErrors(boxId, list) {
  $(boxId).innerHTML = '';
  list.forEach(t => {
    const d = document.createElement('div');
    d.className = 'alert alert-error';
    d.textContent = t;
    $(boxId).appendChild(d);
  });
}

/*  Page switching  */
function go(view) {
  const loggedIn = !!db.currentUser();
  // Protect pages: you must be logged in for dashboard/profile
  if (!loggedIn && (view === 'dashboard' || view === 'profile')) view = 'login';
  // Already logged in? skip login/register
  if (loggedIn && (view === 'login' || view === 'register')) view = 'dashboard';

  VIEWS.forEach(v => $('view-' + v).classList.toggle('hidden', v !== view));
  $('topbar').classList.toggle('hidden', !loggedIn);

  if (view === 'dashboard') renderDashboard();
  if (view === 'profile')   renderProfile();
  if (location.hash !== '#' + view) location.hash = view;
}
document.addEventListener('click', e => {
  const el = e.target.closest('[data-go]');
  if (el) go(el.dataset.go);
});
window.addEventListener('hashchange', () => go(location.hash.slice(1) || 'login'));

/*  REGISTER */
$('registerForm').addEventListener('submit', async e => {
  e.preventDefault();
  const username = $('r-username').value.trim();
  const email    = $('r-email').value.trim().toLowerCase();
  const password = $('r-password').value;
  const confirm  = $('r-confirm').value;
  const errors = [];

  if (!/^[A-Za-z0-9_]{3,30}$/.test(username)) errors.push('Username must be 3-30 characters: letters, numbers or underscore.');
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) errors.push('Please enter a valid email address.');
  if (password.length < 8) errors.push('Password must be at least 8 characters.');
  if (password !== confirm) errors.push('Passwords do not match.');

  const users = db.users();
  if (!errors.length && users.some(u => u.username.toLowerCase() === username.toLowerCase() || u.email === email)) {
    errors.push('That username or email is already registered.');
  }
  if (errors.length) return showErrors('register-msg', errors);

  users.push({
    id: crypto.randomUUID(),
    username, email,
    passwordHash: await hashPassword(password),
    attempts: [],        // [{topic: 0-7, score: 0-100}]
    badges: []           // [topic numbers]
  });
  db.saveUsers(users);

  $('registerForm').reset();
  showErrors('register-msg', []);
  go('login');
  showMsg('login-msg', 'Account created! You can log in now.', 'ok');
});

/*  LOGIN  */
$('loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  const identity = $('l-identity').value.trim().toLowerCase();
  const password = $('l-password').value;

  if (!identity || !password) return showErrors('login-msg', ['Please enter your username/email and password.']);

  const hash = await hashPassword(password);
  const user = db.users().find(u =>
    (u.username.toLowerCase() === identity || u.email === identity) && u.passwordHash === hash);

  if (!user) return showErrors('login-msg', ['Wrong username/email or password.']);

  db.setSession(user.id);
  $('loginForm').reset();
  showErrors('login-msg', []);
  go('dashboard');
});

/*  LOGOUT  */
$('logoutBtn').addEventListener('click', () => {
  db.setSession(null);
  go('login');
  showMsg('login-msg', 'You have been logged out. See you soon!', 'ok');
});

/*  DASHBOARD  */
function renderDashboard() {
  const user = db.currentUser();
  if (!user) return go('login');

  $('hello').textContent = 'Hi, ' + user.username + '!';

  const grid = $('topicGrid');
  grid.innerHTML = '';
  let done = 0;

  TOPICS.forEach((title, i) => {
    const scores   = user.attempts.filter(a => a.topic === i).map(a => a.score);
    const best     = scores.length ? Math.max(...scores) : 0;
    const complete = best >= PASS_MARK;
    if (complete) done++;

    const card = document.createElement('article');
    card.className = 'topic' + (complete ? ' is-done' : '');
    card.innerHTML = `
      <span class="topic-title"></span>
      <span class="topic-meta">${complete ? 'Completed' : 'Not completed'} | Best: ${best}/100 | Attempts: ${scores.length}</span>
      <span class="bar"><i style="width:${best}%"></i></span>
      ${user.badges.includes(i) ? '<span class="badge">Badge earned</span>' : ''}
      <button class="btn btn-small demo-btn" type="button">Demo: add test score</button>
      <span class="demo">(for testing only - Irhan's quiz will replace this)</span>`;
    card.querySelector('.topic-title').textContent = title;   // link to lesson page goes here later
    card.querySelector('.demo-btn').addEventListener('click', () => addDemoScore(i));
    grid.appendChild(card);
  });

  // 10 points per correct answer = the score of every attempt
  $('st-points').textContent = user.attempts.reduce((sum, a) => sum + a.score, 0);
  $('st-badges').textContent = user.badges.length;
  $('st-done').textContent   = done + '/8';
}

// TEMPORARY - lets you see the dashboard update. Delete when the real quiz exists.
function addDemoScore(topic) {
  const users = db.users();
  const user = users.find(u => u.id === db.sessionId());
  const score = Math.floor(Math.random() * 11) * 10;        // 0,10,...,100
  user.attempts.push({ topic, score });
  if (score >= PASS_MARK && !user.badges.includes(topic)) user.badges.push(topic);  // badge only once
  db.saveUsers(users);
  renderDashboard();
}

/*  PROFILE  */
function renderProfile() {
  const user = db.currentUser();
  if (!user) return go('login');
  $('p-username').value = user.username;
  $('p-email').value = user.email;
  showErrors('profile-msg', []);
}

$('detailsForm').addEventListener('submit', e => {
  e.preventDefault();
  const username = $('p-username').value.trim();
  const email = $('p-email').value.trim().toLowerCase();
  const errors = [];
  if (!/^[A-Za-z0-9_]{3,30}$/.test(username)) errors.push('Username must be 3-30 characters: letters, numbers or underscore.');
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) errors.push('Please enter a valid email address.');

  const users = db.users();
  const me = users.find(u => u.id === db.sessionId());
  if (!errors.length && users.some(u => u.id !== me.id && (u.username.toLowerCase() === username.toLowerCase() || u.email === email))) {
    errors.push('That username or email is already used by someone else.');
  }
  if (errors.length) return showErrors('profile-msg', errors);

  me.username = username; me.email = email;
  db.saveUsers(users);
  showMsg('profile-msg', 'Profile updated.', 'ok');
});

$('passwordForm').addEventListener('submit', async e => {
  e.preventDefault();
  const cur = $('p-current').value, nw = $('p-new').value, cf = $('p-confirm').value;
  const users = db.users();
  const me = users.find(u => u.id === db.sessionId());
  const errors = [];

  if (await hashPassword(cur) !== me.passwordHash) errors.push('Current password is wrong.');
  if (nw.length < 8) errors.push('New password must be at least 8 characters.');
  if (nw !== cf) errors.push('New passwords do not match.');
  if (errors.length) return showErrors('profile-msg', errors);

  me.passwordHash = await hashPassword(nw);
  db.saveUsers(users);
  $('passwordForm').reset();
  showMsg('profile-msg', 'Password changed.', 'ok');
});

$('deleteBtn').addEventListener('click', () => {
  if (!confirm('Delete your account? This cannot be undone.')) return;
  db.saveUsers(db.users().filter(u => u.id !== db.sessionId()));
  db.setSession(null);
  go('login');
  showMsg('login-msg', 'Your account was deleted.', 'ok');
});

/* START  */
go(location.hash.slice(1) || 'login');
