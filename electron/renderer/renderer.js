'use strict';

const elements = {
  appShell: document.querySelector('.app-shell'),
  startupScreen: document.getElementById('startup-screen'),
  startupHeading: document.getElementById('startup-heading'),
  startupMessage: document.getElementById('startup-message'),
  startupProgress: document.getElementById('startup-progress'),
  startupProgressBar: document.getElementById('startup-progress-bar'),
  startupProgressLabel: document.getElementById('startup-progress-label'),
  startupProgressDetail: document.getElementById('startup-progress-detail'),
  startupError: document.getElementById('startup-error'),
  startupRetry: document.getElementById('startup-retry'),
  overviewAddDocuments: document.getElementById('overview-add-documents'),
  overviewAddFolder: document.getElementById('overview-add-folder'),
  librarySelect: document.getElementById('library-select'),
  libraryCount: document.getElementById('library-count'),
  selectedLibrary: document.getElementById('selected-library-name'),
  libraryNote: document.getElementById('library-note'),
  refresh: document.getElementById('refresh-button'),
  newLibrary: document.getElementById('new-library-button'),
  navOverview: document.getElementById('nav-overview'),
  navDocuments: document.getElementById('nav-documents'),
  navChat: document.getElementById('nav-chat'),
  chatPage: document.getElementById('chat-page'),
  conversationList: document.getElementById('conversation-list'),
  newChat: document.getElementById('new-chat-button'),
  knowledgeModeSelect: document.getElementById('knowledge-mode-select'),
  chatEmpty: document.getElementById('chat-empty'),
  chatMessages: document.getElementById('chat-messages'),
  chatForm: document.getElementById('chat-form'),
  chatInput: document.getElementById('chat-input'),
  chatSend: document.getElementById('chat-send'),
  chatHint: document.getElementById('chat-hint'),
  overviewPage: document.getElementById('overview-page'),
  documentsPage: document.getElementById('documents-page'),
  documentsTitle: document.getElementById('documents-library-title'),
  documentsNote: document.getElementById('documents-library-note'),
  documentsList: document.getElementById('documents-list'),
  foldersList: document.getElementById('folders-list'),
  refreshDocuments: document.getElementById('refresh-documents'),
  addDocuments: document.getElementById('add-documents'),
  addFolder: document.getElementById('add-folder'),
  renameLibrary: document.getElementById('rename-library'),
  deleteLibrary: document.getElementById('delete-library'),
  toast: document.getElementById('toast'),
  libraryDialog: document.getElementById('library-dialog'),
  libraryDialogForm: document.getElementById('library-dialog-form'),
  libraryDialogTitle: document.getElementById('library-dialog-title'),
  libraryDialogDescription: document.getElementById('library-dialog-description'),
  libraryNameInput: document.getElementById('library-name-input'),
  libraryDialogSave: document.getElementById('library-dialog-save'),
  libraryDialogCancel: document.getElementById('library-dialog-cancel'),
  confirmDialog: document.getElementById('confirm-dialog'),
  confirmDialogTitle: document.getElementById('confirm-dialog-title'),
  confirmDialogMessage: document.getElementById('confirm-dialog-message'),
  confirmDialogAccept: document.getElementById('confirm-dialog-accept'),
  confirmDialogCancel: document.getElementById('confirm-dialog-cancel'),
  confirmDialogIcon: document.getElementById('confirm-dialog-icon')
};

const pendingRequests = new Map();
let libraries = [];
let selectedLibraryId = null;
let backendReady = false;
let engineReady = false;
let backendEventUnsubscribe;
let setupEventUnsubscribe;
let startupInProgress = false;
let documentsLoadInProgress = false;
let documentsSyncActive = false;
let toastTimer;
let libraryDialogMode = null;
let libraryDialogLibraryId = null;
let confirmDialogResolver = null;
let activeConversationId = null;
let activeChatMessages = [];
let chatBusy = false;
let knowledgeMode = (() => {
  try {
    const saved = localStorage.getItem('vokt.knowledgeMode');
    return saved === 'documents_only' || saved === 'documents_and_general'
      ? saved : 'documents_and_general';
  } catch {
    return 'documents_and_general';
  }
})();

function showToast(message, isError = false) {
  elements.toast.textContent = message;
  elements.toast.classList.toggle('toast-error', isError);
  elements.toast.classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => elements.toast.classList.remove('visible'), 4000);
}

function sendRequest(type, payload = {}, expectedType = type, timeoutMs = 30000) {
  if (!backendReady) return Promise.reject(new Error('The local backend is not ready yet.'));
  const requestId = crypto.randomUUID();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pendingRequests.delete(requestId);
      reject(new Error('The local backend did not respond in time.'));
    }, timeoutMs);
    pendingRequests.set(requestId, { expectedType, resolve, reject, timer });
    window.vault.sendBackendMessage({ ...payload, type, request_id: requestId }).catch(error => {
      const pending = pendingRequests.get(requestId);
      if (!pending) return;
      pendingRequests.delete(requestId);
      clearTimeout(timer);
      reject(error);
    });
  });
}

function handleBackendEvent(event) {
  if (!event || typeof event.type !== 'string') return;

  if (event.type === 'ready') {
    backendReady = true;
    elements.startupHeading.textContent = 'Preparing your workspace';
    elements.startupMessage.textContent = 'Starting the local AI engine and loading your models…';
    startEngine();
  } else if (event.type === 'error') {
    const pending = event.request_id ? pendingRequests.get(event.request_id) : null;
    if (pending) {
      pendingRequests.delete(event.request_id);
      clearTimeout(pending.timer);
      pending.reject(new Error(event.message || 'The backend reported an error.'));
    } else if (!engineReady) {
      showStartupError(event.message || 'The local services could not be started.');
    } else {
      showToast(event.message || 'The backend reported an error.', true);
    }
  }

  for (const [requestId, pending] of pendingRequests) {
    const matchesRequest = event.request_id
      ? event.request_id === requestId
      : event.type === pending.expectedType;
    if (matchesRequest && event.type === pending.expectedType) {
      pendingRequests.delete(requestId);
      clearTimeout(pending.timer);
      pending.resolve(event);
      break;
    }
  }

  if (event.type === 'engine_status' || event.type === 'engine_started' || event.type === 'engine_stopped') {
    updateEngine(event);
  }
}

function updateEngine(event) {
  const state = event.state || (event.type === 'engine_stopped' ? 'stopped' : 'unknown');
  engineReady = state === 'ready';
  elements.chatSend.disabled = !selectedLibraryId || !engineReady || chatBusy;
  elements.chatHint.textContent = !selectedLibraryId
    ? 'Create or select a library to begin.'
    : knowledgeMode === 'documents_only'
      ? 'Answers use only evidence found in this library.'
      : 'Answers distinguish your documents from the AI model’s general knowledge.';
}

function showPage(page) {
  const documents = page === 'documents';
  const chat = page === 'chat';
  elements.overviewPage.hidden = documents || chat;
  elements.documentsPage.hidden = !documents;
  elements.chatPage.hidden = !chat;
  for (const [button, active] of [
    [elements.navOverview, !documents && !chat],
    [elements.navDocuments, documents],
    [elements.navChat, chat]
  ]) {
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  if (documents) loadDocumentsWorkspace();
  if (chat) loadChatWorkspace();
}

function renderLibraries() {
  const previous = selectedLibraryId;
  elements.librarySelect.replaceChildren();
  if (!libraries.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'No libraries yet';
    elements.librarySelect.append(option);
    selectedLibraryId = null;
  } else {
    for (const library of libraries) {
      const option = document.createElement('option');
      option.value = String(library.id);
      option.textContent = library.name;
      elements.librarySelect.append(option);
    }
    selectedLibraryId = libraries.some(item => item.id === previous) ? previous : libraries[0].id;
    elements.librarySelect.value = String(selectedLibraryId);
  }
  elements.librarySelect.disabled = !backendReady || libraries.length === 0;
  elements.libraryCount.textContent = String(libraries.length);
  const selected = libraries.find(item => item.id === selectedLibraryId);
  elements.selectedLibrary.textContent = selected ? selected.name : 'None';
  elements.libraryNote.textContent = selected
    ? 'This is the active workspace. Your documents and conversations will be organized inside it.'
    : 'Create a library to begin organizing your documents.';
  elements.documentsTitle.textContent = selected ? selected.name : 'No library selected';
  elements.documentsNote.textContent = selected
    ? 'Files and watched folders below belong to this library.'
    : 'Create a library before adding documents.';
  elements.chatSend.disabled = !selected || !engineReady || chatBusy;
  elements.chatHint.textContent = !selected
    ? 'Create or select a library to begin.'
    : knowledgeMode === 'documents_only'
      ? 'Answers use only evidence found in this library.'
      : 'Answers distinguish your documents from the AI model’s general knowledge.';
  const hasLibrary = Boolean(selected);
  for (const control of [elements.addDocuments, elements.addFolder, elements.overviewAddDocuments, elements.overviewAddFolder, elements.renameLibrary, elements.deleteLibrary]) {
    control.disabled = !hasLibrary;
  }
  return previous !== selectedLibraryId;
}

async function loadLibraries() {
  try {
    const response = await sendRequest('library_list', {}, 'library_list');
    libraries = Array.isArray(response.libraries) ? response.libraries : [];
    const changed = renderLibraries();
    if (changed && !elements.documentsPage.hidden) await loadDocumentsWorkspace();
    if (changed && !elements.chatPage.hidden) {
      activeConversationId = null;
      activeChatMessages = [];
      renderChatMessages();
      await loadChatWorkspace();
    }
  } catch (error) {
    showToast(error.message, true);
  }
}

async function refreshWorkspace() {
  if (!backendReady || !engineReady) return;
  await loadLibraries();
  if (!elements.documentsPage.hidden) await loadDocumentsWorkspace();
  if (!elements.chatPage.hidden) await loadChatWorkspace();
}

function showConfirmDialog({ title, message, confirmText = 'Continue', danger = false }) {
  return new Promise(resolve => {
    confirmDialogResolver = resolve;
    elements.confirmDialogTitle.textContent = title;
    elements.confirmDialogMessage.textContent = message;
    elements.confirmDialogAccept.textContent = confirmText;
    elements.confirmDialogAccept.classList.toggle('danger-button', danger);
    elements.confirmDialogAccept.classList.toggle('primary-button', !danger);
    elements.confirmDialogIcon.classList.toggle('warning', danger);
    elements.confirmDialogIcon.textContent = danger ? '!' : '?';
    elements.confirmDialog.hidden = false;
    elements.confirmDialogCancel.focus();
  });
}

function closeConfirmDialog(confirmed) {
  elements.confirmDialog.hidden = true;
  if (confirmDialogResolver) {
    const resolve = confirmDialogResolver;
    confirmDialogResolver = null;
    resolve(confirmed);
  }
}

elements.confirmDialogAccept.addEventListener('click', () => closeConfirmDialog(true));
elements.confirmDialogCancel.addEventListener('click', () => closeConfirmDialog(false));
elements.confirmDialog.addEventListener('click', event => {
  if (event.target === elements.confirmDialog) closeConfirmDialog(false);
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !elements.confirmDialog.hidden) closeConfirmDialog(false);
});

function openLibraryDialog(mode, library = null) {
  libraryDialogMode = mode;
  libraryDialogLibraryId = library ? library.id : null;
  const isRename = mode === 'rename';
  elements.libraryDialogTitle.textContent = isRename ? 'Rename library' : 'Create a library';
  elements.libraryDialogDescription.textContent = isRename
    ? 'Choose a new name for this library.'
    : 'Give your new library a name.';
  elements.libraryDialogSave.textContent = isRename ? 'Save changes' : 'Create library';
  elements.libraryNameInput.value = isRename ? library.name : '';
  elements.libraryDialog.hidden = false;
  elements.libraryNameInput.focus();
  elements.libraryNameInput.select();
}

function closeLibraryDialog() {
  elements.libraryDialog.hidden = true;
  libraryDialogMode = null;
  libraryDialogLibraryId = null;
}

async function submitLibraryDialog(event) {
  event.preventDefault();
  const name = elements.libraryNameInput.value.trim();
  if (!name) {
    showToast('Please enter a library name.', true);
    elements.libraryNameInput.focus();
    return;
  }
  elements.libraryDialogSave.disabled = true;
  try {
    if (libraryDialogMode === 'rename') {
      const result = await sendRequest('library_rename', {
        library_id: libraryDialogLibraryId, name
      }, 'library_renamed');
      if (!result.renamed) {
        showToast('The library could not be renamed.', true);
        return;
      }
      await loadLibraries();
      showToast('Library renamed.');
    } else if (libraryDialogMode === 'create') {
      await sendRequest('library_create', { name }, 'library_created');
      await loadLibraries();
      showToast('Library created.');
    }
    closeLibraryDialog();
  } catch (error) {
    showToast(error.message, true);
  } finally {
    elements.libraryDialogSave.disabled = false;
  }
}

async function createLibrary() {
  openLibraryDialog('create');
}

async function renameCurrentLibrary() {
  const library = libraries.find(item => item.id === selectedLibraryId);
  if (!library) return;
  openLibraryDialog('rename', library);
}

async function deleteCurrentLibrary() {
  const library = libraries.find(item => item.id === selectedLibraryId);
  if (!library) return;
  const confirmed = await showConfirmDialog({
    title: 'Delete this library?',
    message: 'Delete "' + library.name + '" and all its indexed documents, watched-folder registrations, and conversations? Original files on disk will NOT be deleted. This cannot be undone.',
    confirmText: 'Delete library',
    danger: true
  });
  if (!confirmed) return;
  try {
    const result = await sendRequest('library_delete', { library_id: selectedLibraryId }, 'library_deleted');
    if (result.deleted) {
      showToast('Library and indexed data deleted. Original files were left untouched.');
      await loadLibraries();
      await loadDocumentsWorkspace();
    } else {
      showToast('That library no longer exists.', true);
    }
  } catch (error) {
    showToast(error.message, true);
  }
}

function renderConversationList(conversations) {
  elements.conversationList.replaceChildren();
  if (!conversations.length) {
    elements.conversationList.append(createElement('p', 'empty-state', 'No conversations yet. Ask your first question to start one.'));
    return;
  }
  for (const conversation of conversations) {
    const row = createElement('div', 'conversation-row');
    const button = createElement('button', 'conversation-item' +
      (conversation.id === activeConversationId ? ' active' : ''));
    button.type = 'button';
    button.append(createElement('span', 'conversation-title', conversation.title || 'New conversation'));
    button.append(createElement('span', 'conversation-meta',
      (Number(conversation.message_count) || 0) + ' messages'));
    button.addEventListener('click', () => openConversation(conversation.id));

    const remove = createElement('button', 'conversation-delete-button', '×');
    remove.type = 'button';
    remove.title = 'Delete conversation';
    remove.setAttribute('aria-label', 'Delete conversation: ' + (conversation.title || 'New conversation'));
    remove.addEventListener('click', () => deleteConversation(conversation));
    row.append(button, remove);
    elements.conversationList.append(row);
  }
}

function renderSourceCard(source) {
  const card = createElement('article', 'source-inline-card');
  card.append(createElement('strong', 'source-title', source.filename || 'Source document'));
  const location = [
    source.heading,
    source.page_number != null ? 'Page ' + source.page_number : null,
    source.chapter
  ].filter(Boolean).join(' · ');
  if (location) card.append(createElement('span', 'source-location', location));
  if (source.path) card.append(createElement('span', 'source-path', source.path));
  if (source.excerpt) card.append(createElement('p', 'source-excerpt', source.excerpt));
  return card;
}

function renderAssistantResponse(response, sources, sectionType = null, originalQuestion = '') {
  const block = createElement('section', 'answer-response');
  const body = createElement('div', 'answer-paragraph');
  const citationPattern = /\[S(\d+)\]/g;
  const sourceIds = [];
  let lastIndex = 0;
  let match;

  while ((match = citationPattern.exec(response)) !== null) {
    if (match.index > lastIndex) {
      body.append(document.createTextNode(response.slice(lastIndex, match.index)));
    }
    const sourceId = 'S' + match[1];
    if (!sourceIds.includes(sourceId)) sourceIds.push(sourceId);
    lastIndex = citationPattern.lastIndex;
  }
  if (lastIndex < response.length) {
    body.append(document.createTextNode(response.slice(lastIndex)));
  }
  if (sectionType) {
    block.append(createElement(
      'div',
      'answer-provenance ' + sectionType,
      sectionType === 'general'
        ? 'GENERAL KNOWLEDGE · AI MODEL'
        : 'FROM YOUR DOCUMENTS'
    ));
  }
  block.append(body);

  const controls = createElement('div', 'answer-controls');
  const resolvedSources = sourceIds
    .map(sourceId => (sources || []).find(item => item.source_id === sourceId))
    .filter(Boolean);

  {
    const isGeneralKnowledge = sectionType === 'general';
    const topicMatch = response.match(/^\s*(?:(?:[*-]|\d+[.)])\s+)?\*\*(.+?):?\*\*/);
    const topic = topicMatch
      ? topicMatch[1].trim().replace(/\s+/g, ' ')
      : null;
    const exploreLabel = topic ? 'Explore ' + topic : 'Explore More';
    const explore = createElement('button', 'inline-explore-button', exploreLabel);
    explore.type = 'button';
    explore.addEventListener('click', () => {
      const responseContext = response
        .replace(/\[S\d+\]/g, '')
        .replace(/\*\*/g, '')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 1200);
      // Explore follow-ups can themselves become the previous user message.
      // Strip existing prefixes so chained exploration stays readable.
      const sourceQuestion = String(originalQuestion || '')
        .replace(/^(?:\s*explore\s+)+/i, '')
        .trim();
      const subjectMatch = sourceQuestion.match(/\bwhat\s+can\s+i\s+use\s+(.+?)\s+for\b/i)
        || sourceQuestion.match(/\busing\s+(.+?)\s+for\b/i)
        || sourceQuestion.match(/\buse\s+(.+?)\s+for\b/i);
      const subject = subjectMatch ? subjectMatch[1].replace(/[?.,]+$/, '').trim() : '';
      const displayPrompt = topic
        ? (subject
          ? 'Explore using ' + subject + ' for ' + topic.toLowerCase()
          : 'Explore ' + topic.toLowerCase() + ' in more detail')
        : (sourceQuestion
          ? 'Explore ' + sourceQuestion.replace(/[?]+$/, '').trim()
          : 'Explore this answer in more detail');
      const contextualQuestion = isGeneralKnowledge
        ? [
          'Explore this selected general-knowledge topic in greater depth using the AI model’s general knowledge only.',
          sourceQuestion ? 'Original question: ' + sourceQuestion : '',
          topic ? 'Selected topic: ' + topic : '',
          responseContext ? 'Previously provided general-knowledge explanation: ' + responseContext : '',
          'Expand with useful additional details and practical applications. Do not simply repeat the previous explanation. Do not refer to indexed documents or document search.'
        ].filter(Boolean).join('\n\n')
        : [
          'Explore the selected topic in greater depth using only additional information supported by the indexed documents.',
          sourceQuestion ? 'Original question: ' + sourceQuestion : '',
          topic ? 'Selected topic: ' + topic : '',
          responseContext ? 'Previously provided answer for this topic: ' + responseContext : '',
          'Provide additional relevant details and practical applications. Do not simply repeat the previous answer.'
        ].filter(Boolean).join('\n\n');
      const priorSourceChunkIds = isGeneralKnowledge ? [] : resolvedSources
        .map(source => Number(source.chunk_id))
        .filter(chunkId => Number.isInteger(chunkId) && chunkId > 0);
      const retrievalQuery = isGeneralKnowledge ? null
        : [subject, topic, sourceQuestion].filter(Boolean).join(' ').slice(0, 300);
      submitChatQuestion(
        { preventDefault() {} },
        {
          displayText: displayPrompt,
          question: contextualQuestion,
          ...(retrievalQuery ? { retrievalQuery } : {}),
          priorSourceChunkIds,
          exploreFollowUp: true,
          generalKnowledgeFollowUp: isGeneralKnowledge
        }
      );
    });
    controls.append(explore);
  }

  if (resolvedSources.length) {
    resolvedSources.forEach((source, index) => {
      const group = createElement('div', 'inline-source-group');
      const label = resolvedSources.length > 1 ? 'Source ' + (index + 1) : 'Source';
      const toggle = createElement('button', 'inline-source-button', label);
      toggle.type = 'button';
      toggle.setAttribute('aria-expanded', 'false');
      const card = renderSourceCard(source);
      card.hidden = true;
      toggle.addEventListener('click', () => {
        card.hidden = !card.hidden;
        toggle.setAttribute('aria-expanded', String(!card.hidden));
      });
      group.append(toggle, card);
      controls.append(group);
    });
  }

  const divider = document.createElement('hr');
  divider.className = 'answer-divider';
  block.append(divider);
  if (controls.childNodes.length) block.append(controls);
  return block;
}

function splitAssistantResponses(raw) {
  const lines = String(raw || '').split(/\r?\n/);
  const responses = [];
  let current = [];
  const isBullet = line => /^\s*(?:[*-]|\d+[.)])\s+/.test(line);
  const isSectionHeading = line => /^\s*\*\*[^*]+\*\*\s*:?[ \t]*$/.test(line);
  const flush = () => {
    const response = current.join('\n').trim();
    if (response) responses.push(response);
    current = [];
  };

  for (const line of lines) {
    if (isBullet(line)) {
      flush();
      current.push(line);
    } else if (isSectionHeading(line) && current.length) {
      flush();
      current.push(line);
      flush();
    } else if (!line.trim()) {
      if (current.length) flush();
    } else {
      current.push(line);
    }
  }
  flush();
  return responses;
}

function renderAssistantContent(message, originalQuestion = '') {
  const content = createElement('div', 'message-content assistant-content');
  const raw = String(message.content || '');
  const sectionPattern = /^\*\*(From your documents|General knowledge \(AI model\))\*\*\s*$/gm;
  const sections = Array.from(raw.matchAll(sectionPattern));

  if (sections.length) {
    sections.forEach((match, index) => {
      const sectionStart = match.index + match[0].length;
      const sectionEnd = index + 1 < sections.length ? sections[index + 1].index : raw.length;
      const sectionText = raw.slice(sectionStart, sectionEnd).trim();
      const sectionType = match[1] === 'General knowledge (AI model)' ? 'general' : 'documents';
      if (!sectionText) return;

      // Keep each topic as its own response block so its provenance, citations,
      // Sources controls, and Explore action stay attached to that answer.
      let responses = splitAssistantResponses(sectionText);
      // Models sometimes add a citation-free lead-in before the actual
      // document-backed entries. It adds no information, so omit it.
      if (sectionType === 'documents' && responses.length > 1 &&
          /^(?:based on|according to) the (?:supplied|provided) documents\b/i.test(responses[0]) &&
          !/\[S\d+\\]/.test(responses[0]) && /:$/.test(responses[0].trim())) {
        responses = responses.slice(1);
      }
      for (const response of responses) {
        content.append(renderAssistantResponse(response, message.sources, sectionType, originalQuestion));
      }
    });
    return content;
  }

  for (const response of splitAssistantResponses(raw)) {
    content.append(renderAssistantResponse(response, message.sources, null, originalQuestion));
  }
  return content;
}

function renderChatMessages() {
  elements.chatMessages.replaceChildren();
  const hasMessages = activeChatMessages.length > 0;
  elements.chatEmpty.hidden = hasMessages;
  elements.chatMessages.hidden = !hasMessages;
  for (let index = 0; index < activeChatMessages.length; index += 1) {
    const message = activeChatMessages[index];
    const previousUserMessage = message.role === 'assistant'
      ? activeChatMessages.slice(0, index).reverse().find(item => item.role === 'user')
      : null;
    const originalUserMessage = message.role === 'assistant'
      ? activeChatMessages.slice(0, index).reverse().find(item =>
        item.role === 'user' && !/^\s*explore\s+/i.test(item.content || '')
      ) || previousUserMessage
      : null;
    const row = createElement('article', 'chat-message ' + message.role);
    row.append(createElement('div', 'message-role', message.role === 'user' ? 'YOU' : 'VAULTOFKNOWNTEXT'));
    row.append(message.role === 'assistant' && !message.error
      ? renderAssistantContent(message, originalUserMessage?.content || '')
      : createElement('div', 'message-content', message.content || ''));
    elements.chatMessages.append(row);
  }
  if (chatBusy) {
    const thinking = createElement('div', 'chat-thinking');
    thinking.setAttribute('role', 'status');
    thinking.setAttribute('aria-label', 'AI is thinking');
    const spinner = createElement('span', 'thinking-spinner');
    spinner.setAttribute('aria-hidden', 'true');
    thinking.append(spinner);
    thinking.append(createElement('span', 'thinking-label', 'Thinking…'));
    elements.chatMessages.append(thinking);
  }
  // Keep the latest submitted question at the top of the chat viewport.
  // Long answers can then continue below it without forcing the user to scroll back up.
  const userMessages = elements.chatMessages.querySelectorAll('.chat-message.user');
  const latestPrompt = userMessages[userMessages.length - 1];
  if (latestPrompt) {
    const containerRect = elements.chatMessages.getBoundingClientRect();
    const promptRect = latestPrompt.getBoundingClientRect();
    const containerStyle = window.getComputedStyle(elements.chatMessages);
    const paddingTop = Number.parseFloat(containerStyle.paddingTop) || 0;
    elements.chatMessages.scrollTop += promptRect.top - containerRect.top - paddingTop;
  }
}

async function loadChatWorkspace() {
  if (!backendReady || !selectedLibraryId) {
    renderConversationList([]);
    activeConversationId = null;
    activeChatMessages = [];
    renderChatMessages();
    return;
  }
  elements.conversationList.replaceChildren(createElement('p', 'empty-state', 'Loading conversations…'));
  try {
    const response = await sendRequest('conversation_list', {
      library_id: selectedLibraryId
    }, 'conversation_list');
    if (response.library_id !== selectedLibraryId) return;
    renderConversationList(Array.isArray(response.conversations) ? response.conversations : []);
  } catch (error) {
    showToast(error.message, true);
  }
}

async function deleteConversation(conversation) {
  const confirmed = await showConfirmDialog({
    title: 'Delete this conversation?',
    message: 'Permanently delete "' + (conversation.title || 'New conversation') +
      '" and its messages? Your indexed documents, embeddings, and original files will not be changed.',
    confirmText: 'Delete conversation',
    danger: true
  });
  if (!confirmed) return;
  try {
    const result = await sendRequest('conversation_delete', {
      library_id: selectedLibraryId,
      conversation_id: conversation.id
    }, 'conversation_deleted');
    if (!result.deleted) {
      showToast('That conversation could not be found.', true);
      await loadChatWorkspace();
      return;
    }
    if (activeConversationId === conversation.id) {
      activeConversationId = null;
      activeChatMessages = [];
      renderChatMessages();
    }
    await loadChatWorkspace();
    showToast('Conversation deleted.');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function openConversation(conversationId) {
  if (!selectedLibraryId || !conversationId) return;
  try {
    const response = await sendRequest('conversation_get', {
      library_id: selectedLibraryId,
      conversation_id: conversationId
    }, 'conversation');
    if (response.library_id !== selectedLibraryId || !response.conversation) return;
    activeConversationId = response.conversation.id;
    activeChatMessages = Array.isArray(response.conversation.messages)
      ? response.conversation.messages
      : [];
    renderConversationListFromCurrent();
    renderChatMessages();
  } catch (error) {
    showToast(error.message, true);
  }
}

function renderConversationListFromCurrent() {
  loadChatWorkspace();
}

function startNewChat() {
  activeConversationId = null;
  activeChatMessages = [];
  renderChatMessages();
  renderConversationListFromCurrent();
  elements.chatInput.focus();
}

function updateKnowledgeMode() {
  knowledgeMode = elements.knowledgeModeSelect.value === 'documents_only'
    ? 'documents_only' : 'documents_and_general';
  try {
    localStorage.setItem('vokt.knowledgeMode', knowledgeMode);
  } catch {
    // The selected mode remains active for this session if storage is unavailable.
  }
  elements.chatHint.textContent = knowledgeMode === 'documents_only'
    ? 'Answers use only evidence found in this library.'
    : 'Answers distinguish your documents from the AI model’s general knowledge.';
}

async function submitChatQuestion(event, followUpQuestion = null) {
  if (event && typeof event.preventDefault === 'function') event.preventDefault();
  const isFollowUpObject = Boolean(followUpQuestion && typeof followUpQuestion === 'object');
  const exploreFollowUp = Boolean(isFollowUpObject && followUpQuestion.exploreFollowUp);
  const generalKnowledgeFollowUp = Boolean(isFollowUpObject && followUpQuestion.generalKnowledgeFollowUp);
  const displayText = isFollowUpObject
    ? String(followUpQuestion.displayText || followUpQuestion.question || '').trim()
    : String(followUpQuestion ?? elements.chatInput.value).trim();
  const question = isFollowUpObject
    ? String(followUpQuestion.question || followUpQuestion.displayText || '').trim()
    : displayText;
  const retrievalQuery = isFollowUpObject && followUpQuestion.retrievalQuery
    ? String(followUpQuestion.retrievalQuery).trim()
    : null;
  const priorSourceChunkIds = isFollowUpObject && Array.isArray(followUpQuestion.priorSourceChunkIds)
    ? followUpQuestion.priorSourceChunkIds
    : [];
  if (!question || chatBusy) return;
  if (!selectedLibraryId) {
    showToast('Create or select a library first.', true);
    return;
  }
  if (!engineReady) {
    showToast('The local workspace is not ready. Restart the app and try again.', true);
    return;
  }
  chatBusy = true;
  elements.chatInput.disabled = true;
  elements.chatSend.disabled = true;
  elements.chatSend.textContent = 'Thinking…';
  elements.chatHint.textContent = generalKnowledgeFollowUp
    ? 'Expanding the selected topic using general knowledge…'
    : knowledgeMode === 'documents_only'
      ? 'Searching your library and preparing a grounded answer…'
      : 'Searching your library and preparing an answer with clearly separated knowledge sources…';
  activeChatMessages.push({ role: 'user', content: displayText, sources: [] });
  renderChatMessages();
  elements.chatInput.value = '';
  try {
    const response = await sendRequest('library_ask', {
      library_id: selectedLibraryId,
      question,
      ...(exploreFollowUp ? {
        explore_follow_up: true,
        display_question: displayText,
        ...(retrievalQuery ? { retrieval_query: retrievalQuery } : {}),
        ...(priorSourceChunkIds.length ? { prior_source_chunk_ids: priorSourceChunkIds } : {})
      } : {}),
      ...(generalKnowledgeFollowUp ? { general_knowledge_follow_up: true } : {}),
      knowledge_mode: generalKnowledgeFollowUp ? 'documents_and_general' : knowledgeMode,
      ...(activeConversationId ? { conversation_id: activeConversationId } : {})
    }, 'library_answer', 300000);
    activeConversationId = response.conversation_id;
    activeChatMessages.push({
      role: 'assistant',
      content: response.answer || '',
      sources: Array.isArray(response.sources) ? response.sources : []
    });
    renderChatMessages();
    await loadChatWorkspace();
  } catch (error) {
    activeChatMessages.push({
      role: 'assistant',
      content: 'I couldn’t complete that request. ' + error.message,
      sources: [],
      error: true
    });
    renderChatMessages();
    showToast(error.message, true);
  } finally {
    chatBusy = false;
    elements.chatInput.disabled = false;
    elements.chatSend.disabled = !selectedLibraryId || !engineReady;
    elements.chatSend.textContent = 'Send question';
    elements.chatHint.textContent = knowledgeMode === 'documents_only'
      ? 'Answers use only evidence found in this library.'
      : 'Answers distinguish your documents from the AI model’s general knowledge.';
    renderChatMessages();
    elements.chatInput.focus();
  }
}

function formatBytes(value) {
  const bytes = Number(value) || 0;
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
  return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function renderDocuments(documents) {
  elements.documentsList.replaceChildren();
  if (!documents.length) {
    elements.documentsList.append(createElement('p', 'empty-state', 'No documents discovered yet. Add files or watch a folder to get started.'));
    return;
  }
  for (const documentInfo of documents) {
    const row = createElement('div', 'document-row');
    const main = createElement('div', 'document-main');
    main.append(createElement('span', 'document-name', documentInfo.filename));
    main.append(createElement('span', 'document-path', documentInfo.path));
    const chunks = Number(documentInfo.chunk_count) || 0;
    const embedded = Number(documentInfo.embedded_count) || 0;
    const indexed = createElement('div', 'document-meta',
      chunks > 0 ? chunks + ' chunks · ' + formatBytes(documentInfo.size_bytes) : formatBytes(documentInfo.size_bytes));
    const embedding = createElement('div', 'document-meta');
    let statusText;
    let statusClass = 'pending';
    if (documentInfo.status === 'queued') statusText = 'Queued';
    else if (documentInfo.status === 'processing') statusText = 'Processing';
    else if (documentInfo.status === 'error') {
      statusText = 'Failed';
      statusClass = 'failed';
    } else if (chunks > 0 && embedded === chunks) {
      statusText = 'Embeddings ready';
      statusClass = 'complete';
    } else if (chunks > 0) statusText = embedded + '/' + chunks + ' embedded';
    else statusText = 'Waiting to index';
    const pill = createElement('span', 'status-pill ' + statusClass, statusText);
    if (documentInfo.error_message) pill.title = documentInfo.error_message;
    embedding.append(pill);
    const actions = createElement('div', 'row-actions');
    if (documentInfo.status === 'error' && Number.isInteger(documentInfo.folder_id)) {
      const retry = createElement('button', 'small-button', 'Try again');
      retry.type = 'button';
      retry.title = 'Retry indexing this folder. Already indexed, unchanged documents will be skipped.';
      retry.addEventListener('click', () => syncFolder(documentInfo.folder_id, retry));
      actions.append(retry);
    }
    const remove = createElement('button', 'small-button danger', 'Remove');
    remove.type = 'button';
    remove.addEventListener('click', () => removeDocument(documentInfo));
    actions.append(remove);
    row.append(main, indexed, embedding, actions);
    elements.documentsList.append(row);
  }
}

function renderFolders(folders, syncStatus = {}) {
  elements.foldersList.replaceChildren();
  if (!folders.length) {
    elements.foldersList.append(createElement('p', 'empty-state', 'No watched folders. Add a folder to automatically discover supported documents.'));
    return;
  }
  const queued = Array.isArray(syncStatus.queued_folder_ids) ? syncStatus.queued_folder_ids : [];
  for (const folder of folders) {
    const row = createElement('div', 'folder-row');
    const main = createElement('div', 'folder-main');
    main.append(createElement('span', 'folder-path', folder.path));
    const details = createElement('div', 'folder-details');
    details.append(createElement('span', '', folder.recursive ? 'Including subfolders' : 'Top-level files only'));
    const active = syncStatus.active_folder_id === folder.id;
    const isQueued = queued.includes(folder.id);
    details.append(createElement('span', '', active ? 'Processing documents' : (isQueued ? 'Queued for processing' : (folder.enabled ? 'Watching' : 'Disabled'))));
    main.append(details);
    const actions = createElement('div', 'row-actions');
    const sync = createElement('button', 'small-button', active ? 'Processing…' : (isQueued ? 'Queued' : 'Sync now'));
    sync.type = 'button';
    sync.disabled = active || isQueued;
    sync.addEventListener('click', () => syncFolder(folder.id, sync));
    const remove = createElement('button', 'small-button danger', 'Stop watching');
    remove.type = 'button';
    remove.addEventListener('click', () => removeFolder(folder));
    actions.append(sync, remove);
    row.append(main, actions);
    elements.foldersList.append(row);
  }
}

async function loadDocumentsWorkspace() {
  if (documentsLoadInProgress) return;
  if (!backendReady || !selectedLibraryId) {
    renderDocuments([]);
    renderFolders([]);
    return;
  }
  documentsLoadInProgress = true;
  if (!elements.documentsList.childElementCount) {
    elements.documentsList.append(createElement('p', 'empty-state', 'Loading document inventory…'));
  }
  if (!elements.foldersList.childElementCount) {
    elements.foldersList.append(createElement('p', 'empty-state', 'Loading watched folders…'));
  }
  const requestedLibraryId = selectedLibraryId;
  try {
    const [documents, folders, syncStatus] = await Promise.all([
      sendRequest('document_list', { library_id: requestedLibraryId }, 'document_list'),
      sendRequest('folder_list', { library_id: requestedLibraryId }, 'folder_list'),
      sendRequest('folder_sync_status', {}, 'folder_sync_status')
    ]);
    if (documents.library_id !== selectedLibraryId || requestedLibraryId !== selectedLibraryId) return;
    renderDocuments(Array.isArray(documents.documents) ? documents.documents : []);
    renderFolders(Array.isArray(folders.folders) ? folders.folders : [], syncStatus);
    documentsSyncActive = Boolean(syncStatus.active_folder_id) ||
      (Array.isArray(syncStatus.queued_folder_ids) && syncStatus.queued_folder_ids.length > 0);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    documentsLoadInProgress = false;
  }
}

async function addFolder() {
  if (!selectedLibraryId) return;
  try {
    const path = await window.vault.pickFolder();
    if (!path) return;
    const result = await sendRequest('folder_add', {
      library_id: selectedLibraryId, path, recursive: true
    }, 'folder_added', 30000);
    await loadDocumentsWorkspace();
    showToast('Folder added. ' + (result.discovered || 0) + ' supported file(s) queued for one-at-a-time indexing.');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function syncFolder(folderId, button) {
  button.disabled = true;
  button.textContent = 'Queuing…';
  try {
    await sendRequest('folder_sync', { folder_id: folderId }, 'folder_sync_queued', 30000);
    await loadDocumentsWorkspace();
    showToast('Folder sync queued. Documents will be processed one at a time.');
  } catch (error) {
    showToast(error.message, true);
    button.disabled = false;
    button.textContent = 'Sync now';
  }
}

async function addDocuments() {
  if (!selectedLibraryId) return;
  try {
    const paths = await window.vault.pickDocuments();
    if (!paths || !paths.length) return;
    let indexed = 0;
    let queued = 0;
    let failed = 0;
    for (const path of paths) {
      try {
        const result = await sendRequest('document_ingest', {
          library_id: selectedLibraryId, path
        }, 'document_ingested', 300000);
        if (result.embedding_error) throw new Error(result.embedding_error);
        indexed += 1;
        if (result.queued) queued += 1;
      } catch (error) {
        failed += 1;
        showToast('Could not process ' + path.split(/[\\/]/).pop() + ': ' + error.message, true);
      }
    }
    await loadDocumentsWorkspace();
    if (failed) showToast(indexed + ' file(s) added; ' + queued + ' queued; ' + failed + ' failed.', true);
    else if (queued) showToast(indexed + ' file(s) added; automatic processing is queued.');
    else showToast(indexed + ' file(s) indexed and automatically processed.');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function addFolder() {
  if (!selectedLibraryId) return;
  try {
    const path = await window.vault.pickFolder();
    if (!path) return;
    const result = await sendRequest('folder_add', {
      library_id: selectedLibraryId, path, recursive: true
    }, 'folder_added', 300000);
    const summary = result.sync || {};
    await loadDocumentsWorkspace();
    showToast('Folder added: ' + (summary.indexed || 0) + ' indexed, ' +
      (summary.unchanged || 0) + ' unchanged, ' + (summary.deleted || 0) +
      ' removed from index, ' + ((summary.errors || []).length) + ' errors.');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function syncFolder(folderId, button) {
  button.disabled = true;
  button.textContent = 'Syncing…';
  try {
    const result = await sendRequest('folder_sync', { folder_id: folderId }, 'folder_synced', 300000);
    await loadDocumentsWorkspace();
    showToast('Sync complete: ' + (result.indexed || 0) + ' indexed, ' +
      (result.unchanged || 0) + ' unchanged, ' + (result.deleted || 0) +
      ' removed from index, ' + ((result.errors || []).length) + ' errors.');
  } catch (error) {
    showToast(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = 'Sync now';
  }
}

async function removeFolder(folder) {
  const confirmed = await showConfirmDialog({
    title: 'Stop watching this folder?',
    message: 'Documents already indexed from this folder will remain in the library. No files on disk will be changed.',
    confirmText: 'Stop watching',
    danger: true
  });
  if (!confirmed) return;
  try {
    const result = await sendRequest('folder_remove', { folder_id: folder.id }, 'folder_removed');
    await loadDocumentsWorkspace();
    showToast(result.removed ? 'Folder watch removed. Indexed documents were retained.' : 'Folder was already removed.');
  } catch (error) {
    showToast(error.message, true);
  }
}

async function removeDocument(documentInfo) {
  const confirmed = await showConfirmDialog({
    title: 'Remove document from index?',
    message: 'Remove "' + documentInfo.filename + '" from this library? The original file on disk will not be deleted.',
    confirmText: 'Remove document',
    danger: true
  });
  if (!confirmed) return;
  try {
    const result = await sendRequest('document_delete', {
      library_id: selectedLibraryId, path: documentInfo.path
    }, 'document_deleted');
    await loadDocumentsWorkspace();
    showToast(result.deleted ? 'Document removed from the index. Original file was left untouched.' : 'Document was not found in this library.');
  } catch (error) {
    showToast(error.message, true);
  }
}


function handleSetupEvent(event) {
  if (!event || typeof event.phase !== 'string') return;
  if (event.phase === 'error') {
    showStartupError(event.message || 'First-run setup failed.');
    return;
  }

  const headings = {
    python: ['Preparing your private runtime', 'Installing the local Python environment…'],
    starting: ['Preparing your workspace', 'Downloading and verifying local inference components…'],
    runtime_prepare: ['Preparing the inference runtime', 'Getting the local inference engine ready…'],
    runtime_download: ['Downloading the inference runtime', 'Downloading the components needed to run AI locally…'],
    model_prepare: ['Preparing your AI models', 'Getting your local AI models ready…'],
    model_download: ['Downloading your AI models', 'Downloading the language and embedding models…'],
    complete: ['Starting your workspace', 'All components have been downloaded and verified. Starting local services…']
  };
  const copy = headings[event.phase] || ['Preparing your workspace', event.message || 'Setting up local components…'];
  elements.startupHeading.textContent = copy[0];
  elements.startupMessage.textContent = event.message || copy[1];

  if (Number.isFinite(event.bytes_received)) {
    elements.startupProgress.hidden = false;
    const received = Number(event.bytes_received);
    const total = Number(event.total_bytes) || 0;
    const percent = total > 0 ? Math.min(100, received / total * 100) : 0;
    elements.startupProgressBar.style.width = percent.toFixed(1) + '%';
    elements.startupProgressLabel.textContent = (event.asset_id || 'Component') +
      ' — ' + formatBytes(received) + (total > 0 ? ' of ' + formatBytes(total) : ' downloaded');
    elements.startupProgressDetail.textContent = total > 0 ? Math.floor(percent) + '% complete' : 'Download in progress';
  } else if (event.phase === 'python' || event.phase === 'starting' ||
             event.phase === 'runtime_prepare' || event.phase === 'model_prepare') {
    elements.startupProgress.hidden = false;
    elements.startupProgressBar.style.width = '0%';
    elements.startupProgressLabel.textContent = event.message || copy[1];
    elements.startupProgressDetail.textContent = 'This is a one-time setup. Downloads can resume if interrupted.';
  }
}

function showStartupError(message) {
  elements.startupHeading.textContent = 'We couldn’t start your workspace';
  elements.startupMessage.textContent = 'VaultOfKnownText could not prepare or start its local services.';
  elements.startupError.textContent = message;
  elements.startupError.hidden = false;
  elements.startupRetry.hidden = false;
  elements.startupRetry.textContent = 'Try again';
  startupInProgress = false;
}

function finishStartup() {
  elements.startupScreen.hidden = true;
  elements.appShell.hidden = false;
}

async function startEngine() {
  if (startupInProgress || engineReady) return;
  startupInProgress = true;
  elements.startupRetry.hidden = true;
  elements.startupError.hidden = true;
  elements.startupProgress.hidden = true;
  elements.startupHeading.textContent = 'Preparing your workspace';
  elements.startupMessage.textContent = 'Starting the local AI engine and loading your models…';
  try {
    const response = await sendRequest('engine_start', {}, 'engine_started', 300000);
    updateEngine(response);
    if (!engineReady) throw new Error(response.detail || 'The local AI engine did not become ready.');
    finishStartup();
    startupInProgress = false;
    await refreshWorkspace();
  } catch (error) {
    showStartupError(error.message || 'The local AI engine could not be started.');
  }
}

async function initialize() {
  if (!backendEventUnsubscribe) backendEventUnsubscribe = window.vault.onBackendEvent(handleBackendEvent);
  if (!setupEventUnsubscribe) setupEventUnsubscribe = window.vault.onSetupEvent(handleSetupEvent);
  elements.startupRetry.hidden = true;
  elements.startupError.hidden = true;
  elements.startupProgress.hidden = true;
  elements.startupHeading.textContent = 'Preparing your workspace';
  elements.startupMessage.textContent = 'First launch downloads and verifies local AI components. An internet connection is required; after setup, the app works offline.';
  try {
    await window.vault.startSetup();
    const backend = await window.vault.getBackendStatus();
    if (!backend.running) throw new Error('The local application service did not start. Please try again.');
    backendReady = true;
    await window.vault.sendBackendMessage({ type: 'ping' });
  } catch (error) {
    showStartupError(error.message || 'The local workspace could not be prepared.');
  }
}

elements.librarySelect.addEventListener('change', async () => {
  const previousLibraryId = selectedLibraryId;
  selectedLibraryId = Number(elements.librarySelect.value) || null;
  renderLibraries();
  if (previousLibraryId !== selectedLibraryId) {
    activeConversationId = null;
    activeChatMessages = [];
    renderChatMessages();
  }
  if (!elements.documentsPage.hidden) await loadDocumentsWorkspace();
  if (!elements.chatPage.hidden) await loadChatWorkspace();
});
elements.newLibrary.addEventListener('click', createLibrary);
elements.libraryDialogForm.addEventListener('submit', submitLibraryDialog);
elements.libraryDialogCancel.addEventListener('click', closeLibraryDialog);
elements.libraryDialog.addEventListener('click', event => {
  if (event.target === elements.libraryDialog) closeLibraryDialog();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !elements.libraryDialog.hidden) closeLibraryDialog();
});
elements.refresh.addEventListener('click', refreshWorkspace);
elements.startupRetry.addEventListener('click', () => {
  if (backendReady) startEngine();
  else initialize();
});
elements.overviewAddDocuments.addEventListener('click', addDocuments);
elements.overviewAddFolder.addEventListener('click', addFolder);
elements.navOverview.addEventListener('click', () => showPage('overview'));
elements.navDocuments.addEventListener('click', () => showPage('documents'));
elements.navChat.addEventListener('click', () => showPage('chat'));
elements.newChat.addEventListener('click', startNewChat);
elements.knowledgeModeSelect.value = knowledgeMode;
elements.knowledgeModeSelect.addEventListener('change', updateKnowledgeMode);
elements.chatForm.addEventListener('submit', submitChatQuestion);
elements.chatInput.addEventListener('keydown', event => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    elements.chatForm.requestSubmit();
  }
});
elements.refreshDocuments.addEventListener('click', loadDocumentsWorkspace);
elements.addDocuments.addEventListener('click', addDocuments);
elements.addFolder.addEventListener('click', addFolder);
elements.renameLibrary.addEventListener('click', renameCurrentLibrary);
elements.deleteLibrary.addEventListener('click', deleteCurrentLibrary);

initialize();

setInterval(() => {
  if (!elements.documentsPage.hidden && backendReady && selectedLibraryId && documentsSyncActive) {
    loadDocumentsWorkspace();
  }
}, 2500);
