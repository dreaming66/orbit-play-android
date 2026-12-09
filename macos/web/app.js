const $ = id => document.getElementById(id);
function syncWindowFocus() {
  document.documentElement.dataset.windowFocused = String(document.hasFocus());
}
window.addEventListener('focus', syncWindowFocus);
window.addEventListener('blur', syncWindowFocus);
syncWindowFocus();
const token = location.hash.slice(1) || sessionStorage.getItem('orbit-play-session') || '';
if (token) sessionStorage.setItem('orbit-play-session', token);
history.replaceState(null, '', '/');
let state = {stage:'find',busy:false}, pending = false, notice = '', loaded = false;
// The interface language. The English text is the key, as in Orbit Store: a phrase without a
// translation shows in English. t('…') translates; N('…') marks a text in a table that is
// translated where it is shown. The catalogue is loaded before the first render (start, below).
let catalogue = {};
const N = text => text;
function t(text, values) {
  const phrase = catalogue[text] || text;
  return values ? phrase.replace(/\{(\w+)\}/g, (match, name) => name in values ? String(values[name]) : match) : phrase;
}
// The page's own text: each element marked data-i18n is one phrase, inline markup included, and
// labels, placeholders and tooltips are phrases too.
function translatePage() {
  for (const el of document.querySelectorAll('[data-i18n]')) {
    const phrase = catalogue[el.innerHTML.replace(/\s+/g, ' ').trim()];
    if (phrase) el.innerHTML = phrase;
  }
  for (const name of ['aria-label', 'placeholder', 'title', 'alt'])
    for (const el of document.querySelectorAll('[' + name + ']')) {
      const phrase = catalogue[el.getAttribute(name)];
      if (phrase) el.setAttribute(name, phrase);
    }
}
let screen = 'home';
let renderedStage = 'find';
// The saved console address last copied into the address field. Polling must not
// overwrite an address the user has typed but not submitted yet.
let shownHost;
// The action this window last started, so only its button shows progress.
let lastAction = '';
const menuItems = [...document.querySelectorAll('.menu-item')];
function selectMenu(item) {
  menuItems.forEach(button => button.classList.toggle('selected', button === item));
}
const CODEC_LABELS = {h264: 'H.264', hevc: 'HEVC', hevc_hdr: 'H.265 HDR 10-bit'};
function applyTheme(theme) {
  const mode = (theme === 'light' || theme === 'dark') ? theme
    : (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
  document.documentElement.dataset.theme = mode;
  const meta = $('meta-theme-color');
  if (meta) meta.content = mode === 'light' ? '#F3F6FB' : '#070A11';
}
function syncNavActive() {
  const activeId = $('settings-dialog').open ? 'settings'
    : $('controls-dialog').open ? 'controls'
    : $('app-settings-dialog').open ? 'app-settings'
    : screen === 'console' ? 'console' : 'home';
  for (const id of ['home', 'settings', 'controls', 'console', 'app-settings']) {
    $(id).classList.toggle('active', id === activeId);
  }
}
function updateLiveQualityPreview() {
  const el = $('quality-live-preview');
  if (!el) return;
  const res = choice('resolution') || 720;
  const fps = choice('fps') || 60;
  const codec = choice('codec') || 'h264';
  const br = Number($('bitrate').value);
  const mbps = Number.isFinite(br) && br >= 1 && br <= 50 ? br : 10;
  el.textContent = res + 'p · ' + fps + ' FPS · ' + (CODEC_LABELS[codec] || 'H.264') + ' · ' + mbps + ' Mbps';
}
function showScreen(next) {
  screen = next;
  document.body.dataset.screen = next;
  $('home-screen').hidden = next !== 'home';
  $('console-screen').hidden = next !== 'console';
  syncNavActive();
  render(state);
  const target = next === 'home' ? $('play') :
    state.stage === 'find' ? $('host') : state.stage === 'trust' ? $('code') : $('card-title');
  if (next === 'home') selectMenu($('play'));
  requestAnimationFrame(() => target.focus({preventScroll:true}));
  window.scrollTo(0,0);
}
menuItems.forEach(item => {
  item.addEventListener('focus', () => selectMenu(item));
  item.addEventListener('pointerenter', () => { if (!item.disabled) item.focus({preventScroll:true}); });
});
document.addEventListener('keydown', event => {
  if (document.querySelector('dialog[open]')) return;
  if (event.key === 'Escape' && screen !== 'home') {
    event.preventDefault(); showScreen('home'); return;
  }
  if (screen !== 'home' || !['ArrowDown','ArrowUp','Home','End'].includes(event.key)) return;
  event.preventDefault();
  const items = menuItems.filter(item => !item.disabled);
  if (!items.length) return;
  const index = items.findIndex(item => item.classList.contains('selected'));
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length-1 :
    (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
  items[next].focus();
});
const descriptions = {
  find:[N('Connect your console'),N('Enter your PS5’s local address, then find it. If the Orbit Play helper isn’t running yet, start it from here.')],
  trust:[N('Make this computer yours'),N('Enter the six-digit code from the Orbit Play notification on your PS5. You do this once: the PS5 then remembers this computer.')],
  pair:[N('A local connection'),N('Orbit Play will exchange the Remote Play PIN and account ID for you.')],
  pairing:[N('Pairing with your PS5'),N('Keep this user logged in on your console. This usually takes a few seconds.')],
  ready:[N('Ready when you are'),N('Your pairing is saved for this PS5 user. Use a controller or the player’s keyboard controls.')],
  connecting:[N('Opening your stream'),N('Keep your PS5 on the home screen while the connection starts.')],
  passcode:[N('Enter your passcode'),N('This PS5 profile asks for its login passcode before it streams.')],
  playing:[N('Enjoy your game'),N('Click the player to use your keyboard. Arrow keys navigate, Enter confirms and Esc goes back. Press F1 in the player for all controls.')],
  recovery:[N('Recover account settings'),N('Restore the saved account settings before trying setup again. Your account ID will stay the same.')],
  setup:[N('Enable Remote Play'),N('Experimental: we’ll enable Remote Play for this profile using its existing local account ID.')],
  activation:[N('Set up Remote Play'),N('Experimental: we’ll create a local account ID so this PS5 profile can use Remote Play.')],
  setup_unavailable:[N('Setup unavailable'),N('This PS5 helper does not offer account setup. No setup changes were made.')],
  reconnecting:[N('Restoring your stream'),N('Orbit Play checks the selected PS5 user before each retry. You can stop at any time.')]
};
async function api(path, body) {
  const response = await fetch('/api/'+path, {method:body === undefined ? 'GET':'POST',headers:{Authorization:'Bearer '+token,...(body === undefined ? {}:{'Content-Type':'application/json'})},body:body === undefined ? undefined:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.message || t('The connection could not be completed.'));
  return result;
}
function feedback(message, error=false) {
  $('feedback').hidden = !message;
  $('feedback').textContent = message || '';
  $('feedback').classList.toggle('error',error);
}
function fieldError(id, message='') {
  const input=$(id), error=$(id+'-error');
  input.setAttribute('aria-invalid',String(!!message));
  error.textContent=message; error.hidden=!message;
  if(message) input.focus();
  return !message;
}
for(const id of ['host','code','bitrate','passcode','sensitivity','away-code','anywhere-trust','console-name']) $(id).addEventListener('input',()=>fieldError(id));
function choice(id) { const el = $(id); const checked = el && el.querySelector('input:checked'); return checked ? checked.value : ''; }
function setChoice(id,value) {
  const el = $(id);
  if (el) el.querySelectorAll('input').forEach(input=>{input.checked=input.value===String(value);});
}
function syncBitrate() {
  const value=Number($('bitrate').value);
  if(Number.isFinite(value) && value>=1 && value<=50) $('bitrate').setAttribute('aria-valuenow',String(value));
  else $('bitrate').removeAttribute('aria-valuenow');
  $('bitrate-down').disabled=$('bitrate').disabled || value<=1;
  $('bitrate-up').disabled=$('bitrate').disabled || value>=50;
  if($('bitrate-range')){
    if(Number.isFinite(value) && value>=1 && value<=50) $('bitrate-range').value=String(value);
    $('bitrate-range').disabled=$('bitrate').disabled;
  }
  updateLiveQualityPreview();
}
function stepBitrate(direction) {
  if($('bitrate').disabled) return;
  const value=Number($('bitrate').value);
  $('bitrate').value=Math.min(50,Math.max(1,Math.round(((Number.isFinite(value)?value:10)+direction*.5)*2)/2));
  fieldError('bitrate'); syncBitrate();
}
$('bitrate').addEventListener('input',syncBitrate);
if($('bitrate-range')) $('bitrate-range').addEventListener('input',()=>{
  $('bitrate').value=$('bitrate-range').value;
  fieldError('bitrate');
  syncBitrate();
});
for(const group of ['resolution','fps','codec']) $(group).addEventListener('change',updateLiveQualityPreview);
$('bitrate-down').addEventListener('click',()=>stepBitrate(-1));
$('bitrate-up').addEventListener('click',()=>stepBitrate(1));
$('bitrate').addEventListener('keydown',event=>{
  if(['ArrowUp','ArrowDown','Home','End'].includes(event.key)) {
    event.preventDefault();
    if(event.key==='Home' || event.key==='End') {$('bitrate').value=event.key==='Home'?1:50;fieldError('bitrate');syncBitrate();}
    else stepBitrate(event.key==='ArrowUp'?1:-1);
  }
});
function render(next) {
  const previousStage = renderedStage;
  renderedStage = next.stage;
  state = next;
  const stage=state.stage, busy=state.busy || pending;
  const [title, description]=descriptions[stage] || descriptions.find;
  $('card-title').textContent=t(title);
  $('description').textContent=stage==='find' && (state.consoles || []).length ? t('Choose a saved console, or enter another PS5’s local address and find it. If the Orbit Play helper isn’t running yet, start it from here.') : t(description);
  $('address-field').hidden=stage!=='find'; $('host').required=stage==='find';
  $('code-field').hidden=stage!=='trust'; $('code').required=stage==='trust';
  $('passcode-field').hidden=stage!=='passcode';
  if(stage==='passcode' && state.passcode_incorrect && previousStage!=='passcode') fieldError('passcode',t('That passcode wasn’t accepted. Check it and try again.'));
  if(stage==='passcode' && previousStage!=='passcode' && screen==='home') requestAnimationFrame(()=>showScreen('console'));
  $('actions').hidden=['find','trust'].includes(stage);
  $('active-user').hidden=!state.user; $('active-user').textContent=state.user ? (stage==='playing' ? t('Playing as {user}',{user:state.user}) : t('PS5 profile: {user}',{user:state.user})) : '';
  if(state.host!==shownHost && document.activeElement!==$('host')) {shownHost=state.host; $('host').value=state.host || '';}
  $('primary').textContent=stage==='recovery' ? t('Review restore') : stage==='setup' ? t('Enable Remote Play') : stage==='activation' ? t('Continue') : ['ready','connecting','playing'].includes(stage) ? (stage==='playing'?t('Stream is open'):t('Start playing')) : t('Pair locally');
  $('primary').hidden=['setup_unavailable','passcode'].includes(stage);
  $('find').textContent=busy && stage==='find' && lastAction==='find'?t('Finding…'):t('Find console');
  const replacing=state.error==='version_mismatch' || (busy && lastAction==='replace');
  $('launch').textContent=busy && ['launch','replace'].includes(lastAction)?(lastAction==='replace'?t('Replacing…'):t('Starting…')):replacing?t('Replace helper on PS5'):t('Start helper on PS5');
  $('launch').dataset.replace=replacing?'1':'';
  $('join').textContent=busy && lastAction==='link_join'?t('Connecting…'):t('Connect through Orbit Link');
  const loaderPorts=state.loader || {manager_port:8084,loader_port:9021};
  for(const [id,key] of [['manager-port','manager_port'],['loader-port','loader_port']])
    if(document.activeElement!==$(id) && $(id).dataset.shown!==String(loaderPorts[key])) {$(id).dataset.shown=String(loaderPorts[key]); $(id).value=loaderPorts[key];}
  $('trust').textContent=busy && stage==='trust'?t('Checking…'):t('Trust this computer');
  renderConsoles(busy);
  renderGames(stage);
  // While the answer from Payload Manager is awaited, the box keeps what was chosen.
  const auto=state.autostart;
  if(!(busy && lastAction==='autostart')) $('autostart').checked=auto==='on' || auto==='listed';
  $('autostart-note').textContent=auto==='listed' ? t('Autoload is turned off in Payload Manager on this PS5: turn it on there.') : auto==='on' ? t('On for this PS5.') : '';
  $('stop').hidden=!state.cancellable; $('stop').disabled=pending;
  $('review-restore').disabled=busy || !state.can_restore;
  $('settings-user').textContent=state.user ? t('PS5 profile: {user}',{user:state.user}) : t('Connect your PS5 to set up Remote Play.');
  $('settings-versions').textContent=t('App {app} · PS5 helper {helper}',{app:state.version || '—',helper:state.helper_version || t('not verified')})+(state.firmware ? ' · '+t('PS5 firmware {firmware}',{firmware:state.firmware}) : '');
  const settings = state.settings || {resolution:720,fps:60,bitrate:10000,show_hud:true,theme:'system'};
  applyTheme(settings.theme || 'system');
  setChoice('theme-choice',settings.theme || 'system');
  $('app-show-hud').checked=settings.show_hud!==false;
  const summaryText=settings.resolution+'p · '+settings.fps+' fps · '+settings.bitrate/1000+' Mbps'+(settings.codec==='hevc_hdr'?' · HEVC HDR':settings.codec==='hevc'?' · HEVC':'');
  $('playback-summary').textContent=summaryText;
  if($('tile-playback-sub')) $('tile-playback-sub').textContent=summaryText;
  const hudOn=settings.show_hud!==false;
  if($('home-hud-pill')) {
    $('home-hud-pill').textContent=t('HUD')+' · '+t(hudOn ? 'On' : 'Off');
    $('home-hud-pill').classList.toggle('is-on',hudOn);
  }
  if($('tile-settings-sub')) {
    const themeMap={system:'Follow system',light:'Light',dark:'Dark'};
    $('tile-settings-sub').textContent=t(themeMap[settings.theme || 'system'] || 'Appearance');
  }
  if($('theme-toggle')) {
    const lbl=t('Toggle light or dark theme');
    $('theme-toggle').title=lbl;
    $('theme-toggle').setAttribute('aria-label',lbl);
  }
  $('open-update').hidden=!state.update; $('preview-label').hidden=!!state.update;
  $('open-update').textContent=state.update ? t('Orbit Play {version} is out · See what’s new',{version:state.update.version}) : '';
  const updating=busy && lastAction==='update_app';
  $('update-now').hidden=!state.update || !state.self_update;
  $('update-now').textContent=updating ? (state.message || t('Updating…'))+(state.cancellable ? ' · '+t('Stop') : '') : state.error && lastAction==='update_app' ? t('Update failed · Try again') : t('Update now');
  $('update-now').title=state.error && lastAction==='update_app' ? state.message : '';
  $('update-now').disabled=busy && !updating;
  $('update-check').checked=state.update_check!==false;
  const statuses = {find:N('Connect your console'),trust:N('Trust this computer'),pair:N('Ready to pair'),pairing:N('Pairing…'),ready:N('Ready'),connecting:N('Connecting…'),passcode:N('PS5 passcode needed'),playing:N('Playing'),reconnecting:N('Reconnecting…'),setup:N('Remote Play setup needed'),activation:N('Profile setup needed'),recovery:N('Recovery review needed'),setup_unavailable:N('Setup unavailable')};
  const away=state.link || {};
  // With several saved PS5s, say which one this is.
  const saved=state.consoles || [], current=state.user && saved.length>1 ? saved.find(c=>c.host===state.host) : null;
  const chosen=stage==='ready' && state.game ? (state.games || []).find(g=>g.id===state.game) : null;
  const routeBadge=$('home-route-badge');
  if(routeBadge) {
    const badgeText=away.route==='away' ? t('Away from home') : (state.host || '');
    routeBadge.textContent=badgeText;
    routeBadge.hidden=!badgeText;
  }
  if($('tile-console-sub')) {
    $('tile-console-sub').textContent=state.host ? (consoleLabel(current || saved[0] || {name:state.console_name})+' · '+state.host) : t('Connect your console');
  }
  $('home-status').textContent=(stage==='find' && state.paired ? t('Ready to connect') : t(statuses[stage] || 'Connect your console'))+(current ? ' · '+consoleLabel(current) : '')+(state.user ? ' · '+state.user : '')+(away.route==='away' ? ' · '+t('Away from home') : '')+(chosen ? ' · '+t('starts in {game}',{game:chosen.name}) : '');
  renderAway(away, stage, busy);
  $('home-status').classList.toggle('busy',busy);
  const stopLabels = {playing:N('Stop playing'),connecting:N('Stop connecting'),passcode:N('Stop connecting'),pairing:N('Stop pairing'),reconnecting:N('Stop reconnecting')};
  $('play').textContent=state.cancellable ? t(stopLabels[stage] || 'Stop') : t('Start playing');
  $('play').disabled=pending || (busy && !state.cancellable);
  for(const id of ['find','launch','trust','primary','back','host','code','forget','manager-port','loader-port','autostart','game','power-off','away-off','link-server','link-code','away-code','anywhere-trust','anywhere-server','join','save-settings','resolution','fps','codec','bitrate','bitrate-range','hardware-decoding','show-hud','picture','sound','keyboard','remote-control','reconnect','rumble','triggers','haptics','save-controls','app-show-hud','theme-choice','home-hud-pill']) $(id).disabled=busy;
  $('send-passcode').disabled=pending;
  syncPickers();
  syncBitrate();
  const setupNeeded=['activation_required','remote_play_disabled','recovery_required','setup_unavailable'].includes(state.error);
  // The passcode field shows its own error.
  const message = (screen==='home' && !state.error && !notice) || stage==='passcode' ? '' : setupNeeded ? notice : notice || state.message;
  feedback(message,!!state.error && !setupNeeded);
  if($('settings-dialog').open) $('settings-feedback').textContent=busy ? t('Playback settings can be changed after this operation stops.') : (!setupNeeded && state.message) || t('Applies to the next stream.');
  if(state.preparation && !state.busy && !pending && !$('preparation-dialog').open && !dismissedReview) showReview(state.preparation);
  const number=['find','trust'].includes(stage)?1:['ready','connecting','passcode','playing'].includes(stage)?3:2;
  document.querySelectorAll('.steps li').forEach((el,i)=>{el.classList.toggle('done',i+1<number);if(i+1===number)el.setAttribute('aria-current','step');else el.removeAttribute('aria-current');});
  if(previousStage !== stage && screen === 'console' && !busy && !document.querySelector('dialog[open]')) {
    const target=stage==='trust' ? $('code') : stage==='find' ? $('host') : stage==='passcode' ? $('passcode') : $('card-title');
    requestAnimationFrame(()=>target.focus({preventScroll:true}));
  }
}
// Play away from home: Orbit Link, set up here at home once.
function awayConnection(away){
  if(away.online===false) return t('waiting for your PS5');
  const path=away.path==='direct' ? t('direct connection') : away.path==='relay' ? t('through your server') : t('connecting');
  return path+(away.rtt_ms!=null && away.path ? ' · '+away.rtt_ms+' ms' : '');
}
function renderAway(away, stage, busy){
  $('away').hidden=!(away.available || away.configured) || !state.user || ['find','trust'].includes(stage);
  $('away-on').hidden=!!away.configured; $('away-off').hidden=!away.configured; $('away-server').hidden=!!away.configured;
  $('away-on').disabled=busy || away.route!=='home' || !away.available;
  $('away-on').textContent=busy && lastAction==='link_setup' ? t('Turning on…') : t('Turn on');
  $('away-off').textContent=busy && lastAction==='link_off' ? t('Turning off…') : t('Turn off');
  $('away-status').classList.toggle('on',!!away.configured);
  $('away-state').textContent='· '+(away.configured ? t('on') : t('off'));
  $('away-state').classList.toggle('on',!!away.configured);
  $('away-status').textContent=!away.configured
    ? (away.elsewhere ? t('Play away from home is on for another of your PS5s. It works with one PS5 at a time: turning it on here moves it to this one.')+' ' : '')+t('Play from anywhere with an internet connection, through Orbit Link. Turn it on here, on your home network, once. Away from home, keep the PS5 on (not in Rest Mode) with the Orbit Play helper running.')
    : away.route==='away' ? t('Connected through Orbit Link · {connection}.',{connection:awayConnection(away)})
    : t('On. Away from home, choose Start playing as usual.')+(away.online!==undefined ? ' '+t('Orbit Link: {connection}.',{connection:awayConnection(away)}) : '');
}
$('away-on').addEventListener('click',()=>act('link_setup',{server:$('link-server').value.trim(),code:$('link-code').value.trim()}));
// Saved PS5s: the list on the Find step. Each one keeps its own trust and pairing.
let shownConsoles='', consoleDialog=null;
const consoleLabel=c=>c.name || c.console_name || 'PS5';
function consoleButton(text,label,onClick,className='text-button'){
  const button=document.createElement('button');
  button.type='button';button.className=className;button.textContent=text;button.setAttribute('aria-label',label);
  button.addEventListener('click',onClick);
  return button;
}
function renderConsoles(busy){
  const list=state.consoles || [];
  $('consoles').hidden=!list.length;
  // Rebuilt only when the list changes, so polling never takes the focus from a row.
  const key=JSON.stringify(list);
  if(key!==shownConsoles){
    shownConsoles=key;
    const box=$('console-list');box.textContent='';
    for(const c of list){
      const row=document.createElement('li');row.className='console-row';
      const pick=consoleButton('',t('Connect to {name} at {address}',{name:consoleLabel(c),address:c.host}),()=>{$('host').value=c.host;fieldError('host');act('find',{host:c.host});},'console-pick secondary'+(c.selected?' selected':''));
      const name=document.createElement('span');name.className='console-name';name.textContent=consoleLabel(c);
      const detail=document.createElement('span');detail.className='console-detail';
      detail.textContent=[c.host,c.paired?t('paired'):t('not paired yet'),c.away?t('play away from home'):'',c.selected?t('last used'):''].filter(Boolean).join(' · ');
      pick.append(name,detail);
      row.append(pick,consoleButton(t('Rename'),t('Rename {name} at {address}',{name:consoleLabel(c),address:c.host}),()=>openConsoleDialog('rename',c)),
                 consoleButton(t('Remove'),t('Remove {name} at {address}',{name:consoleLabel(c),address:c.host}),()=>openConsoleDialog('remove',c)));
      box.append(row);
    }
  }
  $('console-list').querySelectorAll('button').forEach(button=>{button.disabled=busy;});
}
function openConsoleDialog(kind,c){
  const removing=kind==='remove';
  consoleDialog={kind,host:c.host};
  $('console-dialog-title').textContent=removing ? t('Remove this PS5?') : t('Name this PS5');
  $('console-dialog-text').textContent=removing
    ? t('{name} at {address} is removed from this computer, with its pairing. Your other PS5s stay. To use it again, find it and enter its trust code.',{name:consoleLabel(c),address:c.host})
    : t('A name for the PS5 at {address} in your list. Leave it empty to show the PS5’s own name.',{address:c.host});
  $('console-name-field').hidden=removing;
  $('console-name').value=removing ? '' : c.name || '';
  fieldError('console-name');
  $('confirm-console').textContent=removing ? t('Remove PS5') : t('Save name');
  $('console-dialog').showModal();
  if(!removing) requestAnimationFrame(()=>$('console-name').select());
}
function confirmConsole(){
  if(!consoleDialog) return;
  const {kind,host}=consoleDialog;
  if(kind==='remove'){$('console-dialog').close();act('remove',{host});return;}
  const name=$('console-name').value.trim().replace(/\s+/g,' ');
  if(!fieldError('console-name',name.length<=40?'':t('Use a name of up to 40 characters.'))) return;
  $('console-dialog').close();act('rename',{host,name});
}
$('confirm-console').addEventListener('click',confirmConsole);
$('cancel-console').addEventListener('click',()=>$('console-dialog').close());
$('console-name').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();confirmConsole();}});
$('console-dialog').addEventListener('close',()=>{consoleDialog=null;});
// Start in a game: the PS5's installed games, as its helper lists them.
let shownGames='';
function renderGames(stage){
  const games=state.games || [];
  $('game-field').hidden=!games.length || !['ready','connecting','playing','reconnecting'].includes(stage);
  const key=JSON.stringify(games);
  if(key!==shownGames){
    shownGames=key;
    const select=$('game');
    while(select.options.length>1) select.remove(1);
    for(const game of games){
      const option=document.createElement('option');
      option.value=game.id;option.textContent=game.name+(game.platform==='ps4' ? ' (PS4)' : '');
      select.append(option);
    }
    select.dataset.shown='';
  }
  // The saved choice, unless the list is open or a new choice is on its way.
  if(gamePicker.list.hidden && !(pending && lastAction==='game') && $('game').dataset.shown!==String(state.game || '')){
    $('game').dataset.shown=String(state.game || '');
    $('game').value=games.some(g=>g.id===state.game) ? state.game : '';
  }
}
$('game').addEventListener('change',()=>{$('game').dataset.shown='?';act('game',{id:$('game').value});});
// Lists in the page's style: a button and a list the app draws, in front of a hidden <select>
// that keeps the choice and sends its usual change event.
const pickers=[];
function makePicker(id){
  const select=$(id), label=document.querySelector(`label[for="${id}"]`);
  const box=document.createElement('div'), button=document.createElement('button'), list=document.createElement('ul');
  const picker={select,button,list,active:0,refocus:false};
  box.className='picker';
  button.id=id+'-button';button.type='button';button.className='picker-button';
  button.setAttribute('aria-haspopup','listbox');button.setAttribute('aria-expanded','false');button.setAttribute('aria-controls',id+'-list');
  if(select.hasAttribute('aria-describedby')) button.setAttribute('aria-describedby',select.getAttribute('aria-describedby'));
  list.id=id+'-list';list.className='picker-list';list.setAttribute('role','listbox');list.tabIndex=-1;list.hidden=true;
  if(label){
    label.id ||= id+'-label';label.htmlFor=button.id;
    button.setAttribute('aria-labelledby',label.id+' '+button.id);list.setAttribute('aria-labelledby',label.id);
  }
  select.hidden=true;select.tabIndex=-1;select.setAttribute('aria-hidden','true');
  box.append(button,list);select.after(box);
  picker.sync=()=>{
    const option=select.options[select.selectedIndex] || select.options[0];
    button.textContent=option ? option.textContent : '';
    button.disabled=select.disabled;
    // The button is off while a choice is saved; once it is back, so is the keyboard's place.
    if(picker.refocus && !select.disabled){
      picker.refocus=false;
      if(!document.activeElement || document.activeElement===document.body) button.focus({preventScroll:true});
    }
    if((select.disabled || !box.getClientRects().length) && !list.hidden) picker.close(false);
  };
  picker.mark=(index,scroll=true)=>{
    const items=[...list.children];
    if(!items.length) return;
    picker.active=Math.max(0,Math.min(items.length-1,index));
    items.forEach((item,i)=>item.classList.toggle('active',i===picker.active));
    list.setAttribute('aria-activedescendant',items[picker.active].id);
    if(scroll) items[picker.active].scrollIntoView({block:'nearest'});
  };
  picker.open=()=>{
    if(button.disabled) return;
    list.replaceChildren(...[...select.options].map((option,index)=>{
      const item=document.createElement('li');
      item.id=id+'-option-'+index;item.setAttribute('role','option');item.textContent=option.textContent;
      if(option.lang) item.lang=option.lang;
      item.setAttribute('aria-selected',String(index===select.selectedIndex));
      item.addEventListener('pointerdown',event=>event.preventDefault());
      item.addEventListener('pointermove',()=>{if(picker.active!==index) picker.mark(index,false);});
      item.addEventListener('click',()=>picker.choose(index));
      return item;
    }));
    list.hidden=false;button.setAttribute('aria-expanded','true');
    picker.mark(Math.max(0,select.selectedIndex));
    list.focus({preventScroll:true});
  };
  picker.close=(focus=true)=>{
    list.hidden=true;button.setAttribute('aria-expanded','false');list.removeAttribute('aria-activedescendant');
    if(focus) button.focus({preventScroll:true});
  };
  picker.choose=index=>{
    picker.close();
    if(index===select.selectedIndex) return;
    select.selectedIndex=index;picker.sync();
    picker.refocus=true;
    select.dispatchEvent(new Event('change'));
  };
  button.addEventListener('click',()=>list.hidden ? picker.open() : picker.close());
  button.addEventListener('keydown',event=>{
    if(!['ArrowDown','ArrowUp'].includes(event.key)) return;
    event.preventDefault();picker.open();
  });
  list.addEventListener('keydown',event=>{
    const items=[...list.children], moves={ArrowDown:picker.active+1,ArrowUp:picker.active-1,PageDown:picker.active+6,PageUp:picker.active-6,Home:0,End:items.length-1};
    if(event.key==='Tab'){picker.close(false);return;}
    if(event.key in moves) picker.mark(moves[event.key]);
    else if(event.key==='Enter' || event.key===' ') picker.choose(picker.active);
    else if(event.key==='Escape') picker.close();
    else if(event.key.length===1 && !event.ctrlKey && !event.metaKey){
      // Typing a letter jumps to the next entry starting with it.
      const letter=event.key.toLocaleLowerCase();
      for(let step=1;step<=items.length;step++){
        const index=(picker.active+step)%items.length;
        if(items[index].textContent.trim().toLocaleLowerCase().startsWith(letter)){picker.mark(index);break;}
      }
    } else return;
    event.preventDefault();event.stopPropagation();
  });
  list.addEventListener('focusout',event=>{if(event.relatedTarget!==button && !list.contains(event.relatedTarget)) picker.close(false);});
  pickers.push(picker);
  return picker;
}
const gamePicker=makePicker('game');
makePicker('language');
function syncPickers(){for(const picker of pickers) picker.sync();}
// Auto-start: Payload Manager on the PS5 starts the helper by itself.
$('autostart').addEventListener('change',()=>{
  const host=state.stage==='find' ? $('host').value.trim() : state.host;
  if(!host){$('autostart').checked=false;notice=t('Enter your PS5’s address first, then choose this again.');feedback(notice,true);return;}
  act('autostart',{host,enabled:$('autostart').checked,manager_port:$('manager-port').value.trim()});
});
// Set up from anywhere: the away code and trust code from the PS5's own page.
$('join').addEventListener('click',()=>{
  const code=$('away-code').value.trim(), trust=$('anywhere-trust').value.trim();
  if(!fieldError('away-code',/^[A-Za-z0-9-]{4,31}$/.test(code)?'':t('Enter the away code shown on the PS5, such as ABCD-EFGH.'))) return;
  if(!fieldError('anywhere-trust',/^[0-9]{6}$/.test(trust)?'':t('Enter the six-digit trust code shown on the PS5.'))) return;
  $('anywhere-trust').value='';
  act('link_join',{code,trust,server:$('anywhere-server').value.trim()});
});
$('away-off').addEventListener('click',()=>act('link_off'));
// Answers to the running app (a passcode, update settings) never wait for it.
async function immediate(action, values={}) {
  try {state=await api(action,values);render(state);return true;}
  catch(error){feedback(error.message,true);return false;}
}
async function act(action, values={}) {
  if(pending || (state.busy && action!=='stop')) return;
  notice='';
  if(action!=='stop') lastAction=action;
  pending=true;render(state);
  try {state=await api(action,values);} catch(error){state={...state,error:'request',message:error.message};}
  finally{pending=false;render(state);}
}
function sendPasscode(){
  if(!fieldError('passcode',/^[0-9]{4}$/.test($('passcode').value)?'':t('Enter the four digits of this profile’s login passcode.'))) return;
  const code=$('passcode').value;$('passcode').value='';
  immediate('passcode',{code});
}
$('send-passcode').addEventListener('click',sendPasscode);
$('open-update').addEventListener('click',()=>immediate('open_update'));
$('update-now').addEventListener('click',()=>{if(state.busy && lastAction==='update_app') act('stop'); else act('update_app');});
$('update-check').addEventListener('change',()=>immediate('update_check',{enabled:$('update-check').checked}));
$('connect-form').addEventListener('submit',event=>{
  event.preventDefault();
  if(state.stage==='passcode') sendPasscode();
  else if(state.stage==='trust') trust();
  else if(fieldError('host',$('host').value.trim()?'':t('Enter the console address shown on your PS5.'))) act('find',{host:$('host').value.trim()});
});
const loaderValues=()=>({host:$('host').value.trim(),manager_port:$('manager-port').value.trim(),loader_port:$('loader-port').value.trim()});
$('launch').addEventListener('click',()=>{
  if(!fieldError('host',$('host').value.trim()?'':t('Enter your PS5’s local IP address, as shown in its network settings.'))) return;
  if(!$('launch').dataset.replace) {act('launch',loaderValues());return;}
  $('replace-description').textContent=state.helper_version
    ? t('Orbit Play stops the helper running on your PS5 (version {old}), then sends and starts version {new}, the one included with this app.',{old:state.helper_version,new:state.version})
    : t('Orbit Play stops the helper running on your PS5, then sends and starts version {new}, the one included with this app.',{new:state.version});
  $('replace-dialog').showModal();
});
$('cancel-replace').addEventListener('click',()=>$('replace-dialog').close());
$('confirm-replace').addEventListener('click',()=>{$('replace-dialog').close();act('replace',loaderValues());});
function trust(){if(fieldError('code',/^[0-9]{6}$/.test($('code').value)?'':t('Enter the six-digit code shown on your PS5.')))act('trust',{code:$('code').value});}
$('trust').addEventListener('click',trust);
$('primary').addEventListener('click',()=>{if(state.stage==='recovery')review('restore');else if(['activation','setup'].includes(state.stage))review('prepare');else act(state.stage==='ready'?'play':'pair');});
$('stop').addEventListener('click',()=>act('stop'));
$('back').addEventListener('click',()=>act('change'));
$('home').addEventListener('click',()=>showScreen('home'));
$('console').addEventListener('click',()=>showScreen('console'));
$('play').addEventListener('click',()=>{
  if(state.cancellable) act('stop');
  else if(state.stage==='ready' || (state.paired && ['find','pair'].includes(state.stage))) act('play');
  else showScreen('console');
});
function openPlaybackDialog() {
  const settings=state.settings || {resolution:720,fps:60,bitrate:10000,reconnect:true,show_hud:true};
  setChoice('resolution',settings.resolution); setChoice('fps',settings.fps); setChoice('codec',settings.codec || 'h264'); $('bitrate').value=settings.bitrate/1000; $('reconnect').checked=settings.reconnect;
  $('hardware-decoding').checked=settings.hardware_decoding!==false; $('show-hud').checked=settings.show_hud!==false; setChoice('rumble',settings.rumble || 'normal');
  $('triggers').checked=settings.triggers!==false; $('haptics').checked=settings.haptics!==false; $('sound').checked=settings.sound!==false;
  setChoice('picture',settings.picture || 'fit'); $('keyboard').checked=settings.keyboard!==false; $('remote-control').checked=settings.remote_control===true;
  $('power-off').checked=settings.power_off===true; $('fullscreen').checked=settings.fullscreen===true;
  fieldError('bitrate'); syncBitrate();
  $('settings-dialog').showModal();
  syncNavActive();
  render(state);
}
$('settings').addEventListener('click',openPlaybackDialog);
$('home-go-playback').addEventListener('click',openPlaybackDialog);
$('home-quality-pill').addEventListener('click',openPlaybackDialog);
$('home-go-controls').addEventListener('click',()=>$('controls').click());
$('home-go-console').addEventListener('click',()=>showScreen('console'));
$('home-go-settings').addEventListener('click',()=>$('app-settings').click());
$('home-hud-pill').addEventListener('click',()=>{
  const nextHud=!(state.settings && state.settings.show_hud!==false);
  act('settings',{show_hud:nextHud});
});
$('theme-toggle').addEventListener('click',()=>{
  const mode=document.documentElement.dataset.theme==='light' ? 'dark' : 'light';
  applyTheme(mode);
  act('settings',{theme:mode});
});
$('theme-choice').addEventListener('change',()=>{
  const nextTheme=choice('theme-choice') || 'system';
  applyTheme(nextTheme);
  act('settings',{theme:nextTheme});
});
$('app-show-hud').addEventListener('change',()=>{
  act('settings',{show_hud:$('app-show-hud').checked});
});
for(const dlgId of ['settings-dialog','controls-dialog','app-settings-dialog']) {
  $(dlgId).addEventListener('close',syncNavActive);
}
if(window.matchMedia) window.matchMedia('(prefers-color-scheme: light)').addEventListener('change',()=>{
  applyTheme((state.settings || {}).theme || 'system');
});
$('quality-form').addEventListener('submit',event=>{
  event.preventDefault();
  const bitrate=Number($('bitrate').value);
  if(!fieldError('bitrate',Number.isFinite(bitrate) && bitrate>=1 && bitrate<=50 && Number.isInteger(bitrate*2)?'':t('Choose 1–50 Mbps, in steps of 0.5.'))) return;
  act('settings',{resolution:Number(choice('resolution')),fps:Number(choice('fps')),codec:choice('codec'),bitrate:Math.round(bitrate*1000),
    hardware_decoding:$('hardware-decoding').checked,show_hud:$('show-hud').checked,reconnect:$('reconnect').checked,rumble:choice('rumble'),
    triggers:$('triggers').checked,haptics:$('haptics').checked,sound:$('sound').checked,picture:choice('picture'),keyboard:$('keyboard').checked,remote_control:$('remote-control').checked,power_off:$('power-off').checked,fullscreen:$('fullscreen').checked});
});
let dismissedReview=false;
function review(kind){dismissedReview=false;state={...state,preparation:null};$('settings-dialog').close();act('review',{kind});}
function showReview(preparation){
  const restoring=preparation.kind==='restore';
  const creatingID=!restoring && preparation.new_identity;
  $('preparation-title').textContent=restoring ? t('Restore account settings') : creatingID ? t('Create a local account ID') : t('Set up Remote Play');
  $('preparation-user').textContent=t('PS5 profile: {user}',{user:state.user});
  $('preparation-description').textContent=restoring ? t('Restore this profile’s backed-up account settings, including Remote Play settings.') : creatingID ? t('We’ll create a local account ID so this PS5 profile can use Remote Play.') : t('We’ll enable Remote Play for this PS5 profile and keep its existing account ID.');
  $('identity-note').hidden=!restoring && !creatingID;
  $('identity-note').textContent=restoring ? t('The account ID will stay the same to protect newer saves.') : t('Creating this ID may make existing saves inaccessible. A new profile avoids risking existing saves.');
  $('preparation-detail').textContent=restoring ? t('Restart your PS5 and run Orbit Play again after restoring.') : t('We’ll back up the affected account settings. Profile and authentication files stay unchanged.')+' '+(state.firmware_tested ? t('Orbit Play will prepare the live connection when you pair.') : t('After setup, restart your PS5 and run the helper again before pairing.'));
  $('preparation-ack-text').textContent=restoring ? t('I have backed up my saves and want to restore these settings.') : creatingID ? t('I understand the risk to existing saves and want to continue.') : t('I have backed up my saves and want to enable Remote Play.');
  $('preparation-ack').checked=false;$('confirm-preparation').disabled=true;
  $('confirm-preparation').textContent=restoring ? t('Restore settings') : creatingID ? t('Create local ID') : t('Enable Remote Play');
  $('preparation-dialog').showModal();
}
$('preparation-dialog').addEventListener('close',()=>{dismissedReview=true;});
$('preparation-ack').addEventListener('change',()=>{$('confirm-preparation').disabled=!$('preparation-ack').checked;});
$('cancel-preparation').addEventListener('click',()=>$('preparation-dialog').close());
$('confirm-preparation').addEventListener('click',()=>{if(!$('preparation-ack').checked || !state.preparation)return;const kind=state.preparation.kind;$('preparation-dialog').close();act(kind,{confirmed:true});});
$('review-restore').addEventListener('click',()=>review('restore'));
$('diagnostics').addEventListener('click',async()=>{
  try{const data=await api('diagnostics');const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download='orbit-play-diagnostics.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);notice=t('Diagnostics exported without addresses, names, account IDs, PINs or pairing keys.');feedback(notice);}
  catch(error){feedback(error.message,true);}
});
$('forget').addEventListener('click',async()=>{await act('forget');$('console-options').open=false;});
$('download').addEventListener('click',async()=>{
  try{
    const response=await fetch('/api/helper',{headers:{Authorization:'Bearer '+token}});
    if(!response.ok){const data=await response.json();throw new Error(data.message);}
    const url=URL.createObjectURL(await response.blob());const link=document.createElement('a');link.href=url;link.download='orbit-play.elf';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    notice=t('Saved orbit-play.elf. You only need it to run the helper yourself: Console setup → Start helper on PS5 sends it for you.');feedback(notice);
  }catch(error){feedback(error.message,true);}
});
// Controls: the player's keyboard and mouse layout.
let controlsInfo=null, keymap={}, capture=null, captureStarted=0;
// The character or key a key types (event.key), as the player sees it on this keyboard layout.
const NAMED_KEYS={ArrowUp:'Up',ArrowDown:'Down',ArrowLeft:'Left',ArrowRight:'Right',Enter:'Enter',' ':'Space',
  Escape:'Escape',Backspace:'Backspace',Tab:'Tab',Shift:'Shift',',':'Comma','.':'Period','/':'Slash',';':'Semicolon',
  "'":'Quote','[':'BracketLeft',']':'BracketRight','-':'Minus','=':'Equal','\\':'Backslash','`':'Backquote',
  Insert:'Insert',Delete:'Delete',Home:'Home',End:'End',PageUp:'PageUp',PageDown:'PageDown'};
function keyName(event){
  if(/^[a-z0-9]$/i.test(event.key)) return event.key.toUpperCase();
  if(Object.hasOwn(NAMED_KEYS,event.key)) return NAMED_KEYS[event.key];
  if(/^F([3-9]|1[0-2])$/.test(event.key)) return event.key;
  return null;
}
const keyLabel=key=>controlsInfo.labels[key] || key;
const actionName=action=>(controlsInfo.actions.find(([id])=>id===action) || [action,action])[1];
const copyKeymap=source=>Object.fromEntries(controlsInfo.actions.map(([id])=>[id,[...((source || {})[id] || [])]]));
function controlsNote(message){$('controls-feedback').textContent=message;}
function keyButton(text,label,capturing,onClick,className){
  const button=document.createElement('button');
  button.type='button';button.className=className;button.textContent=capturing?t('Press a key…'):text;
  button.setAttribute('aria-label',label);
  if(capturing) button.dataset.capturing='true';
  button.addEventListener('click',()=>{if(Date.now()-captureStarted>300)onClick();});
  return button;
}
function renderKeymap(){
  const box=$('keymap');box.textContent='';
  for(const [action,name] of controlsInfo.actions){
    const row=document.createElement('div');row.className='keymap-row';
    const title=document.createElement('span');title.className='keymap-action';title.textContent=name;
    const keys=document.createElement('span');keys.className='keymap-keys';
    const list=keymap[action];
    list.forEach((key,index)=>{
      const capturing=!!capture && capture.action===action && capture.index===index;
      const chip=document.createElement('span');chip.className='key-chip';
      chip.append(keyButton(keyLabel(key),capturing?t('Press the new key for {action}',{action:name}):t('{action}: {key}. Choose to change it',{action:name,key:keyLabel(key)}),capturing,()=>startCapture(action,index),'key-change'),
                  keyButton('×',t('Remove {key} from {action}',{key:keyLabel(key),action:name}),false,()=>{list.splice(index,1);controlsNote(t('{key} removed from {action}.',{key:keyLabel(key),action:name}));renderKeymap();},'key-remove'));
      keys.append(chip);
    });
    if(list.length<controlsInfo.max_keys){
      const capturing=!!capture && capture.action===action && capture.index===list.length;
      keys.append(keyButton(t('+ Key'),capturing?t('Press a key for {action}',{action:name}):t('Add a key for {action}',{action:name}),capturing,()=>startCapture(action,list.length),'key-add'));
    }
    row.append(title,keys);box.append(row);
  }
  const active=box.querySelector('[data-capturing]');
  if(active) requestAnimationFrame(()=>active.focus({preventScroll:true}));
}
function startCapture(action,index){capture={action,index};captureStarted=Date.now();controlsNote(t('Press a key or click a mouse button for {action}. Click elsewhere to cancel.',{action:actionName(action)}));renderKeymap();}
function stopCapture(){if(capture){capture=null;controlsNote('');renderKeymap();}}
function assign(key){
  const {action,index}=capture, list=keymap[action];
  capture=null;captureStarted=Date.now();
  if(list.includes(key)){controlsNote(t('{key} is already set for {action}.',{key:keyLabel(key),action:actionName(action)}));renderKeymap();return;}
  let moved='';
  for(const [other] of controlsInfo.actions){
    const at=keymap[other].indexOf(key);
    if(at>=0){keymap[other].splice(at,1);moved=' '+t('It no longer does {action}.',{action:actionName(other)});}
  }
  if(index<list.length) list[index]=key; else list.push(key);
  controlsNote(t('{action}: {key}.',{action:actionName(action),key:keyLabel(key)})+moved);
  renderKeymap();
}
document.addEventListener('keydown',event=>{
  if(!capture) return;
  event.preventDefault();event.stopPropagation();
  if(event.ctrlKey || event.metaKey || event.altKey || ['Control','Meta','Alt','AltGraph','OS'].includes(event.key)) {controlsNote(t('Ctrl, Alt and ⌘ stay with your computer’s shortcuts. Press another key.'));return;}
  if(event.key==='F1' || event.key==='F2') {controlsNote(event.key==='F1'?t('F1 always opens the controls guide. Press another key.'):t('F2 always releases the mouse. Press another key.'));return;}
  const key=keyName(event);
  if(key) assign(key); else controlsNote(event.shiftKey ? t('That key can’t be used with Shift held. Press another key.') : t('That key can’t be used. Press another key.'));
},true);
document.addEventListener('mousedown',event=>{
  if(!capture) return;
  const target=event.target.closest && event.target.closest('[data-capturing]');
  if(!target){stopCapture();return;}
  event.preventDefault();
  const button=['MouseLeft','MouseMiddle','MouseRight'][event.button];
  if(button) assign(button);
},true);
document.addEventListener('contextmenu',event=>{if(capture || (event.target.closest && event.target.closest('[data-capturing]'))) event.preventDefault();});
$('controls-dialog').addEventListener('cancel',event=>{if(capture) event.preventDefault();});
$('controls-dialog').addEventListener('close',()=>{capture=null;stopPad();});
// Controller: what each of its buttons sends, and a live look at it while this screen is open.
let padmap={}, padTimer=null;
const padUsual=()=>Object.fromEntries(controlsInfo.pad_buttons.map(([name,,usual])=>[name,usual]));
function renderPadmap(){
  const box=$('padmap');box.textContent='';
  for(const [name,label] of controlsInfo.pad_buttons){
    const row=document.createElement('div');row.className='keymap-row pad-row';row.dataset.button=name;
    const title=document.createElement('label');title.className='keymap-action';title.htmlFor='pad-'+name;
    const lamp=document.createElement('span');lamp.className='pad-lamp';lamp.setAttribute('aria-hidden','true');
    const text=document.createElement('span');text.dataset.label=label;text.textContent=label;
    title.append(lamp,text);
    const select=document.createElement('select');select.id='pad-'+name;
    for(const [action,actionName] of controlsInfo.pad_actions){
      const option=document.createElement('option');option.value=action;option.textContent=actionName;select.append(option);
    }
    select.value=padmap[name] ?? '';
    select.addEventListener('change',()=>{padmap[name]=select.value;});
    row.append(title,select);box.append(row);
  }
}
function showPad(live){
  const found=live.connected===true;
  const link=live.connection==='usb' ? t('USB cable') : live.connection==='wireless' ? (['ps5','ps4','switch'].includes(live.kind) ? 'Bluetooth' : t('wireless')) : '';
  $('pad-status').textContent=live.streaming ? t('A stream is open, so the controller is with the player. Stop the stream to check it here.')
    : !found ? t('No controller found. Connect one with a USB cable or Bluetooth: it appears here by itself.')
    : [live.name || t('Controller'),link,typeof live.battery==='number' ? t('battery {percent}%',{percent:live.battery}) : ''].filter(Boolean).join(' · ');
  $('pad-live').hidden=!found;
  $('pad-rumble').disabled=!found || live.rumble!==true;
  const sticks=found && live.sticks || [[0,0],[0,0]], triggers=found && live.triggers || [0,0], held=found && live.buttons || [];
  for(const [id,[x,y]] of [['pad-left',sticks[0]],['pad-right',sticks[1]]]){$(id).style.left=(50+x*50)+'%';$(id).style.top=(50+y*50)+'%';}
  $('pad-l2').style.width=(triggers[0]*100)+'%';$('pad-r2').style.width=(triggers[1]*100)+'%';
  for(const row of $('padmap').children){
    const name=row.dataset.button;
    row.classList.toggle('held',held.includes(name) || (name==='left_trigger' && triggers[0]>.3) || (name==='right_trigger' && triggers[1]>.3));
    // A face button also gets the name printed on this controller.
    const text=row.querySelector('[data-label]'), own=found && live.labels && live.labels[name];
    const wanted=text.dataset.label+(own ? ' · '+own : '');
    if(text.textContent!==wanted) text.textContent=wanted;
  }
}
async function pollPad(){try{showPad(await api('controller'));}catch(error){}}
function stopPad(){if(padTimer){clearInterval(padTimer);padTimer=null;immediate('controller_close');}}
$('pad-rumble').addEventListener('click',()=>immediate('controller_rumble'));
$('reset-pad').addEventListener('click',()=>{padmap=padUsual();renderPadmap();controlsNote(t('Controller buttons are back as they come. Save to keep them.'));});
function syncSensitivity(){
  const value=Number($('sensitivity').value);
  $('sensitivity-down').disabled=value<=1; $('sensitivity-up').disabled=value>=10;
  if(Number.isInteger(value) && value>=1 && value<=10) $('sensitivity').setAttribute('aria-valuenow',String(value)); else $('sensitivity').removeAttribute('aria-valuenow');
}
function stepSensitivity(direction){
  const value=Number($('sensitivity').value);
  $('sensitivity').value=Math.min(10,Math.max(1,(Number.isInteger(value)?value:5)+direction));fieldError('sensitivity');syncSensitivity();
}
$('sensitivity').addEventListener('input',syncSensitivity);
$('sensitivity-down').addEventListener('click',()=>stepSensitivity(-1));
$('sensitivity-up').addEventListener('click',()=>stepSensitivity(1));
$('sensitivity').addEventListener('keydown',event=>{if(['ArrowUp','ArrowDown'].includes(event.key)){event.preventDefault();stepSensitivity(event.key==='ArrowUp'?1:-1);}});
$('controls').addEventListener('click',async()=>{
  try{if(!controlsInfo) controlsInfo=await api('controls');}catch(error){feedback(error.message,true);return;}
  const settings=state.settings || {};
  keymap=copyKeymap(settings.keys || controlsInfo.defaults);capture=null;
  $('mouse-aim').checked=settings.mouse_aim===true;$('sensitivity').value=settings.mouse_sensitivity || 5;
  padmap={...padUsual(),...(settings.pad || {})};
  fieldError('sensitivity');syncSensitivity();controlsNote('');renderKeymap();renderPadmap();
  $('controls-dialog').showModal();
  syncNavActive();
  // The controller check runs only while this screen is open.
  await immediate('controller_open');
  if(!padTimer && $('controls-dialog').open){pollPad();padTimer=setInterval(pollPad,120);}
  render(state);
});
$('reset-controls').addEventListener('click',()=>{keymap=copyKeymap(controlsInfo.defaults);capture=null;renderKeymap();controlsNote(t('Default keys restored. Save to keep them.'));});
$('controls-form').addEventListener('submit',async event=>{
  event.preventDefault();
  if(pending || state.busy){controlsNote(t('Controls can be saved once the current operation ends.'));return;}
  const sensitivity=Number($('sensitivity').value);
  if(!fieldError('sensitivity',Number.isInteger(sensitivity) && sensitivity>=1 && sensitivity<=10?'':t('Choose a sensitivity from 1 to 10.'))) return;
  await act('settings',{keys:keymap,mouse_aim:$('mouse-aim').checked,mouse_sensitivity:sensitivity,pad:padmap});
  controlsNote(state.error ? state.message : t('Controls saved for your next stream.'));
});
// Settings on the main menu: the language (the page loads again in it) and the update check.
$('app-settings').addEventListener('click',()=>{$('app-settings-dialog').showModal();syncNavActive();render(state);});
$('language').addEventListener('change',async()=>{if(await immediate('language',{code:$('language').value})) location.reload();});
async function start(){
  try{
    const info=await api('i18n');
    catalogue=info.catalogue || {};
    document.documentElement.lang=info.language;
    document.documentElement.dir=info.right_to_left ? 'rtl' : 'ltr';
    translatePage();
    for(const [code,name] of info.languages){
      const option=document.createElement('option');option.value=code;option.lang=code;option.textContent=name;$('language').append(option);
    }
    $('language').value=info.choice || '';
  }catch(error){}
  poll();
}
async function poll(){
  try {
    const next=await api('state');
    if(!pending)render(next);
    if(!loaded){loaded=true;if(document.activeElement===document.body)$('play').focus({preventScroll:true});}
  } catch(error){feedback(error.message,true);}
  setTimeout(poll,900);
}
start();
