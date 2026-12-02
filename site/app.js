const $ = (id) => document.getElementById(id);
const number = (value) => new Intl.NumberFormat('ru-RU').format(Number(value || 0));

function showMessage(target, message, good = false) {
  target.textContent = message;
  target.classList.remove('hidden');
  target.style.color = good ? '#7ee7bb' : '#f3a5c9';
}

async function api(url, options = {}) {
  const response = await fetch(url, { credentials: 'same-origin', ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || 'Ошибка запроса');
  return data;
}

function setAvatar(photo, fallback) {
  const avatar = $('avatar');
  avatar.textContent = fallback || '?';
  avatar.style.backgroundImage = photo ? `url("${String(photo).replace(/["\\]/g, '')}")` : '';
}

function renderProfile(user) {
  const fullName = [user.first_name, user.last_name].filter(Boolean).join(' ') || user.username || 'Игрок Industria';
  $('player-name').textContent = fullName;
  $('profile-kicker').textContent = user.username ? `@${user.username}` : 'INDUSTRIA PLAYER';
  $('player-prefix').textContent = user.prefix ? `[ ${user.prefix} ]` : 'Префикс не выбран';
  setAvatar(user.photo_url, fullName.slice(0, 1).toUpperCase());
  $('stat-level').textContent = number(user.level);
  $('stat-xp').textContent = number(user.xp);
  $('stat-coins').textContent = number(user.coins);
  $('stat-messages').textContent = number(user.messages);
  const percent = user.needed ? Math.max(0, Math.min(100, user.progress / user.needed * 100)) : 0;
  $('progress-fill').style.width = `${percent}%`;
  $('progress-text').textContent = `${number(user.progress)} / ${number(user.needed)} XP`;
  $('login-area').classList.add('hidden');
  $('logout').classList.remove('hidden');
}

async function loadProfile() {
  try {
    const data = await api('/api/me');
    renderProfile(data.user);
    $('prefix-cost').textContent = number(data.prefix_cost);
  } catch (_) {
    $('login-area').classList.remove('hidden');
  }
}

function renderRanking(players) {
  const target = $('leaderboard');
  if (!players.length) {
    target.innerHTML = '<div class="empty-state">Пока нет игроков в рейтинге. Напиши сообщение в группе, чтобы начать путь.</div>';
    return;
  }
  target.replaceChildren();
  players.forEach((player) => {
    const row = document.createElement('div');
    row.className = 'leader-row';
    row.tabIndex = 0;
    row.setAttribute('role', 'button');
    row.setAttribute('aria-label', `Открыть профиль ${player.username || player.user_id}`);
    const open = () => openPlayer(player.user_id);
    row.addEventListener('click', open);
    row.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
    const cell = document.createElement('div');
    cell.className = 'player-cell';
    const place = document.createElement('span');
    place.className = 'place';
    place.textContent = String(player.place).padStart(2, '0');
    const avatar = document.createElement('span');
    avatar.className = 'mini-avatar';
    avatar.textContent = (player.first_name || player.username || '?').slice(0, 1).toUpperCase();
    if (player.photo_url) avatar.style.backgroundImage = `url("${String(player.photo_url).replace(/["\\]/g, '')}")`;
    const details = document.createElement('span');
    const name = document.createElement('strong');
    name.textContent = [player.first_name, player.last_name].filter(Boolean).join(' ') || player.username || 'Игрок Industria';
    const prefix = document.createElement('small');
    prefix.textContent = player.prefix ? `[ ${player.prefix} ]` : (player.username.startsWith('@') ? player.username : 'INDUSTRIA PLAYER');
    details.append(name, prefix);
    cell.append(place, avatar, details);
    const level = document.createElement('span'); level.className = 'rank-value'; level.textContent = player.level;
    const xp = document.createElement('span'); xp.className = 'rank-value'; xp.textContent = number(player.xp) + ' XP';
    const messages = document.createElement('span'); messages.className = 'rank-value messages'; messages.textContent = number(player.messages);
    row.append(cell, level, xp, messages);
    target.append(row);
  });
}

async function loadRanking() {
  try {
    const data = await api('/api/top');
    renderRanking(data.players || []);
  } catch (_) {
    $('leaderboard').innerHTML = '<div class="empty-state">Не удалось загрузить рейтинг.</div>';
  }
}


async function openPlayer(userId) {
  try {
    const data = await api(`/api/player/${encodeURIComponent(userId)}`);
    const user = data.user;
    const name = [user.first_name, user.last_name].filter(Boolean).join(' ') || user.username || 'Игрок Industria';
    $('modal-name').textContent = name;
    $('modal-prefix').textContent = user.prefix ? `[ ${user.prefix} ]` : 'Префикс не выбран';
    $('modal-avatar').textContent = name.slice(0, 1).toUpperCase();
    $('modal-avatar').style.backgroundImage = user.photo_url ? `url("${String(user.photo_url).replace(/["\\]/g, '')}")` : '';
    $('modal-level').textContent = number(user.level);
    $('modal-xp').textContent = number(user.xp);
    $('modal-messages').textContent = number(user.messages);
    $('player-modal').classList.remove('hidden');
  } catch (error) {
    showMessage($('profile-message'), error.message);
  }
}

$('close-player').addEventListener('click', () => $('player-modal').classList.add('hidden'));
$('player-modal').addEventListener('click', (event) => { if (event.target === $('player-modal')) $('player-modal').classList.add('hidden'); });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') $('player-modal').classList.add('hidden'); });

window.onTelegramAuth = async function(user) {
  try {
    await api('/auth/telegram', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(user) });
    await loadProfile();
    await loadRanking();
    showMessage($('profile-message'), 'Вход выполнен. Добро пожаловать в Industria!', true);
  } catch (error) {
    showMessage($('profile-message'), error.message);
  }
};

function addTelegramWidget() {
  const username = (window.INDUSTRIA_BOT_USERNAME || '').trim();
  if (!username) {
    $('login-help').textContent = 'Для входа настрой BOT_USERNAME и домен сайта через BotFather.';
    return;
  }
  const script = document.createElement('script');
  script.async = true;
  script.src = 'https://telegram.org/js/telegram-widget.js?22';
  script.setAttribute('data-telegram-login', username);
  script.setAttribute('data-size', 'large');
  script.setAttribute('data-userpic', 'false');
  script.setAttribute('data-onauth', 'onTelegramAuth(user)');
  script.setAttribute('data-request-access', 'write');
  $('telegram-login').append(script);
}

$('prefix-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const prefix = $('prefix-input').value.trim();
  try {
    const data = await api('/api/prefix', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prefix }) });
    showMessage($('prefix-message'), `Префикс «${data.prefix}» установлен. Остаток: ${number(data.coins)} монет.`, true);
    $('prefix-input').value = '';
    await loadProfile();
  } catch (error) {
    showMessage($('prefix-message'), error.message);
  }
});

$('logout').addEventListener('click', async () => {
  try { await api('/auth/logout', { method: 'POST' }); } catch (_) {}
  location.reload();
});

addTelegramWidget();
loadProfile();
loadRanking();
