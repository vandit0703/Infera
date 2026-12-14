(() => {
  const app = document.getElementById('chatApp');
  if (!app) return;

  const apiBase = app.dataset.conversationsUrl;
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const conversationList = document.getElementById('conversationList');
  const spacePicker = document.getElementById('chatSpace');
  const transcript = document.getElementById('chatTranscript');
  const composer = document.getElementById('chatComposer');
  const questionInput = document.getElementById('questionInput');
  const sendButton = document.getElementById('sendQuestion');
  const status = document.getElementById('chatStatus');
  const errorBox = document.getElementById('chatError');
  const title = document.getElementById('chatTitle');
  const spaceName = document.getElementById('chatSpaceName');
  const renameButton = document.getElementById('renameConversation');
  const deleteButton = document.getElementById('deleteConversation');
  let currentConversationId = app.dataset.currentId ? Number(app.dataset.currentId) : null;
  let conversations = [];
  let sending = false;
  let retryRequest = null;
  let conversationLoadSequence = 0;

  async function request(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set('Accept', 'application/json');
    if (options.body) headers.set('Content-Type', 'application/json');
    if (options.method && options.method !== 'GET') headers.set('X-CSRFToken', csrfToken);
    const response = await fetch(url, { ...options, headers, credentials: 'same-origin' });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `Request failed (${response.status}).`);
      error.payload = payload;
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = !message;
  }

  function showRetryError(message, retry) {
    errorBox.replaceChildren(document.createTextNode(message + ' '));
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'chat-retry-button';
    button.textContent = 'Retry';
    button.addEventListener('click', () => {
      retryRequest = retry;
      questionInput.value = retry.question;
      composer.requestSubmit();
    }, { once: true });
    errorBox.append(button);
    errorBox.hidden = false;
  }

  async function streamRequest(url, body, handlers, signal) {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      signal,
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      const error = new Error(payload.error || `Request failed (${response.status}).`);
      error.payload = payload;
      throw error;
    }
    if (!response.body) throw new Error('Streaming is unavailable in this browser. Please retry.');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let activeEvent = 'message';
    let dataLines = [];
    let accepted = null;
    let result = null;
    const dispatch = () => {
      if (!dataLines.length) { activeEvent = 'message'; return; }
      let payload = {};
      try { payload = JSON.parse(dataLines.join('\n')); } catch (_error) { throw new Error('The answer stream returned invalid data.'); }
      if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('The answer stream returned invalid data.');
      if (activeEvent === 'accepted') {
        if (!payload.user_message || typeof payload.user_message !== 'object') throw new Error('The answer stream returned an invalid accepted event.');
        accepted = payload.user_message;
        handlers.accepted?.(accepted);
      } else if (activeEvent === 'stage') {
        if (typeof payload.stage !== 'string') throw new Error('The answer stream returned an invalid processing stage.');
        handlers.stage?.(payload.stage);
      } else if (activeEvent === 'delta') {
        if (typeof payload.text !== 'string') throw new Error('The answer stream returned an invalid text update.');
        handlers.delta?.(payload.text);
      } else if (activeEvent === 'complete') {
        if (!payload.assistant_message || typeof payload.assistant_message.content !== 'string' || !payload.user_message || !payload.conversation) {
          throw new Error('The answer stream returned an incomplete response.');
        }
        result = payload;
      }
      else if (activeEvent === 'error') {
        const error = new Error(payload.error || 'The answer could not be generated.');
        error.payload = { user_message: payload.user_message || accepted };
        throw error;
      } else throw new Error('The answer stream returned an unknown event.');
      activeEvent = 'message';
      dataLines = [];
    };
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        let boundary;
        while ((boundary = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, boundary).replace(/\r/g, '');
          buffer = buffer.slice(boundary + 2);
          for (const line of block.split('\n')) {
            if (line.startsWith('event:')) activeEvent = line.slice(6).trim();
            else if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart());
          }
          dispatch();
        }
        if (done) break;
      }
    } catch (error) {
      error.payload ||= {};
      error.payload.user_message ||= accepted;
      throw error;
    } finally {
      reader.releaseLock();
    }
    if (!result) {
      const error = new Error('The connection ended before the answer was complete. Retry this question.');
      error.payload = { user_message: accepted };
      throw error;
    }
    return result;
  }

  function formatTime(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }

  document.querySelectorAll('time[data-local-time]').forEach((time) => {
    time.textContent = formatTime(time.dateTime);
  });

  function renderConversationList() {
    conversationList.replaceChildren();
    for (const conversation of conversations) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `conversation-item${conversation.id === currentConversationId ? ' selected' : ''}`;
      button.dataset.conversationId = String(conversation.id);
      const icon = document.createElement('i');
      icon.className = 'bi bi-chat-left-text';
      const label = document.createElement('span');
      label.textContent = conversation.title;
      const date = document.createElement('small');
      date.textContent = new Date(conversation.updated_at).toLocaleDateString([], { month: 'short', day: 'numeric' });
      button.append(icon, label, date);
      button.addEventListener('click', () => loadConversation(conversation.id));
      conversationList.append(button);
    }
  }

  function renderWelcome() {
    const welcome = document.createElement('div');
    welcome.className = 'chat-welcome';
    const mark = document.createElement('span');
    mark.className = 'welcome-mark';
    mark.innerHTML = '<i class="bi bi-stars"></i>';
    const kicker = document.createElement('div');
    kicker.className = 'panel-kicker';
    kicker.textContent = 'A GOOD PLACE TO BEGIN';
    const heading = document.createElement('h2');
    heading.textContent = 'What would you like to understand?';
    const description = document.createElement('p');
    description.textContent = 'Answers are drawn from documents in your selected space, with source excerpts attached.';
    const suggestions = document.createElement('div');
    suggestions.className = 'suggestion-row';
    for (const text of ['Summarize the key ideas', 'Compare these documents', 'Find a specific detail']) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.suggestion = text;
      button.textContent = text;
      suggestions.append(button);
    }
    welcome.append(mark, kicker, heading, description, suggestions);
    transcript.replaceChildren(welcome);
  }

  function renderSources(sources) {
    if (!sources?.length) return null;
    const list = document.createElement('div');
    list.className = 'source-list';
    const heading = document.createElement('div');
    heading.className = 'source-heading';
    heading.textContent = 'SOURCES';
    list.append(heading);
    for (const source of sources) {
      const card = document.createElement('a');
      card.className = 'source-card';
      card.href = source.url || '#';
      const sourceTitle = document.createElement('span');
      sourceTitle.className = 'source-card-title';
      sourceTitle.textContent = `${source.document_name || 'Document'}${source.page_number ? `, page ${source.page_number}` : source.sheet_name ? `, ${source.sheet_name}` : ''}`;
      const excerpt = document.createElement('span');
      excerpt.className = 'source-card-excerpt';
      excerpt.textContent = source.excerpt || '';
      card.append(sourceTitle, excerpt);
      if (Number.isFinite(Number(source.relevance_score))) {
        const score = document.createElement('span');
        score.className = 'source-card-score';
        score.textContent = `Relevance ${Math.round(Math.max(0, Math.min(1, Number(source.relevance_score))) * 100)}%`;
        card.append(score);
      }
      list.append(card);
    }
    return list;
  }

  function renderAnswer(content, sources) {
    const sourceByLabel = new Map((sources || []).map((source, index) => [String(source.citation_label || index + 1), source]));
    const root = document.createElement('div');
    root.className = 'answer-markdown';
    function inline(parent, text) {
      const pattern = /(\[(\d+)\]|\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`|(https?:\/\/[^\s)]+))/g;
      let cursor = 0;
      for (const match of text.matchAll(pattern)) {
        if (match.index > cursor) parent.append(document.createTextNode(text.slice(cursor, match.index)));
        const source = match[2] ? sourceByLabel.get(match[2]) : null;
        let node;
        if (match[2] && source?.url) {
          node = document.createElement('a');
          node.className = 'inline-citation';
          node.href = source.url;
          node.textContent = match[0];
        } else if (match[3]) {
          node = document.createElement('strong'); node.textContent = match[3];
        } else if (match[4]) {
          node = document.createElement('em'); node.textContent = match[4];
        } else if (match[5]) {
          node = document.createElement('code'); node.textContent = match[5];
        } else if (match[6]) {
          node = document.createElement('a'); node.href = match[6]; node.rel = 'noopener noreferrer'; node.textContent = match[6];
        } else {
          node = document.createTextNode(match[0]);
        }
        parent.append(node);
        cursor = match.index + match[0].length;
      }
      parent.append(document.createTextNode(text.slice(cursor)));
    }
    let paragraph;
    let list;
    for (const line of content.split('\n')) {
      const heading = line.match(/^(#{1,3})\s+(.+)$/);
      const bullet = line.match(/^\s*[-*]\s+(.+)$/);
      if (!line.trim()) { paragraph = null; list = null; continue; }
      if (heading) {
        paragraph = null; list = null;
        const element = document.createElement(`h${heading[1].length}`);
        inline(element, heading[2]); root.append(element);
      } else if (bullet) {
        paragraph = null;
        if (!list) { list = document.createElement('ul'); root.append(list); }
        const item = document.createElement('li'); inline(item, bullet[1]); list.append(item);
      } else {
        list = null;
        if (!paragraph) { paragraph = document.createElement('p'); root.append(paragraph); }
        else paragraph.append(document.createElement('br'));
        inline(paragraph, line);
      }
    }
    return root;
  }

  function appendMessage(message) {
    const article = document.createElement('article');
    article.className = `chat-message message-${message.role}`;
    article.dataset.messageId = String(message.id || 'pending');
    const avatar = document.createElement('span');
    avatar.className = 'message-avatar';
    avatar.textContent = message.role === 'user' ? 'You' : 'in';
    const body = document.createElement('div');
    body.className = 'message-body';
    const meta = document.createElement('div');
    meta.className = 'message-meta';
    const label = document.createElement('span');
    label.textContent = message.role === 'user' ? 'YOU' : 'INFERA';
    const timestamp = document.createElement('time');
    timestamp.dateTime = message.created_at || new Date().toISOString();
    timestamp.textContent = formatTime(timestamp.dateTime);
    meta.append(label, timestamp);
    const content = renderAnswer(message.content, message.sources);
    body.append(meta, content);
    const sources = renderSources(message.sources);
    if (sources) body.append(sources);
    article.append(avatar, body);
    transcript.append(article);
    article.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    return article;
  }

  function renderMessages(messages) {
    transcript.replaceChildren();
    if (!messages?.length) {
      renderWelcome();
      return;
    }
    for (const message of messages) appendMessage(message);
  }

  function setCurrentConversation(conversation) {
    const nextConversationId = conversation?.id || null;
    if (currentConversationId !== nextConversationId) retryRequest = null;
    conversationLoadSequence += 1;
    currentConversationId = nextConversationId;
    status.textContent = '';
    title.textContent = conversation?.title || 'Ask your documents';
    spaceName.textContent = conversation?.knowledge_space_name
      ? `Knowledge space: ${conversation.knowledge_space_name}`
      : 'Choose a knowledge space to get started.';
    if (conversation?.knowledge_space_id) spacePicker.value = String(conversation.knowledge_space_id);
    renameButton.hidden = !conversation;
    deleteButton.hidden = !conversation;
    renderConversationList();
  }

  async function refreshConversations() {
    conversations = await request(apiBase);
    renderConversationList();
  }

  async function loadConversation(id) {
    const loadSequence = ++conversationLoadSequence;
    showError('');
    status.textContent = '';
    retryRequest = null;
    try {
      const conversation = await request(`${apiBase}/${id}`);
      if (loadSequence !== conversationLoadSequence) return;
      setCurrentConversation(conversation);
      renderMessages(conversation.messages);
      const lastMessage = conversation.messages?.[conversation.messages.length - 1];
      if (lastMessage?.role === 'user') {
        retryRequest = { question: lastMessage.content, userMessageId: lastMessage.id };
        showRetryError('This question has no saved answer yet.', retryRequest);
      }
    } catch (error) {
      if (loadSequence === conversationLoadSequence) showError(error.message);
    }
  }

  async function createConversation({ preserveTranscript = false } = {}) {
    const knowledgeSpaceId = Number(spacePicker.value);
    if (!knowledgeSpaceId) throw new Error('Choose a knowledge space before starting a conversation.');
    const conversation = await request(app.dataset.createUrl, {
      method: 'POST',
      body: JSON.stringify({ knowledge_space_id: knowledgeSpaceId }),
    });
    setCurrentConversation(conversation);
    if (!preserveTranscript) renderMessages([]);
    await refreshConversations();
    return conversation;
  }

  document.getElementById('newConversation').addEventListener('click', async () => {
    showError('');
    try {
      await createConversation();
      questionInput.focus();
    } catch (error) {
      showError(error.message);
    }
  });
  document.getElementById('startConversation').addEventListener('click', async () => {
    showError('');
    try {
      await createConversation();
    } catch (error) {
      showError(error.message);
    }
  });

  composer.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (sending) return;
    const question = questionInput.value.trim();
    if (!question) {
      showError('Enter a question before sending.');
      questionInput.focus();
      return;
    }
    sending = true;
    sendButton.disabled = true;
    status.textContent = 'Understanding your question...';
    showError('');
    let pending;
    let requestConversationId = null;
    let optimisticUserMessage = null;
    const retry = retryRequest;
    retryRequest = null;
    if (retry?.userMessageId) {
      optimisticUserMessage = transcript.querySelector(`[data-message-id="${retry.userMessageId}"]`);
    } else {
      optimisticUserMessage = appendMessage({ role: 'user', content: question });
    }
    const controller = new AbortController();
    const requestTimeout = window.setTimeout(() => controller.abort(), 90000);
    try {
      if (!currentConversationId) await createConversation({ preserveTranscript: true });
      requestConversationId = currentConversationId;
      const conversation = conversations.find((item) => item.id === currentConversationId);
      if (conversation && Number(spacePicker.value) !== conversation.knowledge_space_id) {
        throw new Error('This conversation uses a different knowledge space. Start a new conversation to switch spaces.');
      }
      pending = appendMessage({ role: 'assistant', content: '' });
      pending.classList.add('message-pending');
      const pendingContent = pending.querySelector('.answer-markdown');
      if (!pendingContent) throw new Error('The assistant message could not be initialized. Please retry.');
      const typing = document.createElement('span');
      typing.className = 'generating-indicator';
      typing.setAttribute('aria-label', 'Generating answer');
      typing.innerHTML = '<i></i><i></i><i></i>';
      pendingContent.append(typing);
      let streamedText = '';
      const requestBody = { question };
      if (retry?.userMessageId) requestBody.retry_user_message_id = retry.userMessageId;
      const result = await streamRequest(`${apiBase}/${requestConversationId}/messages`, requestBody, {
        accepted: (message) => { if (message?.id) optimisticUserMessage.dataset.messageId = String(message.id); },
        stage: (value) => {
          if (currentConversationId === requestConversationId) status.textContent = `${value}...`;
        },
        delta: (value) => {
          streamedText += value;
          if (!pending.isConnected || currentConversationId !== requestConversationId) return;
          if (typing.isConnected) typing.remove();
          pendingContent.textContent = streamedText.replace(/\[\d+\]/g, '');
          pending.classList.remove('message-pending');
          pending.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        },
      }, controller.signal);
      pending.remove();
      if (currentConversationId === requestConversationId) {
        optimisticUserMessage.dataset.messageId = String(result.user_message.id);
        appendMessage(result.assistant_message);
        setCurrentConversation(result.conversation);
      }
      try {
        await refreshConversations();
      } catch (_error) {
        if (currentConversationId === requestConversationId) showError('Your answer was saved, but the conversation list could not be refreshed.');
      }
      if (currentConversationId === requestConversationId && questionInput.value.trim() === question) questionInput.value = '';
      if (currentConversationId === requestConversationId) status.textContent = '';
    } catch (error) {
      pending?.remove();
      if (requestConversationId === null || currentConversationId === requestConversationId) {
        if (error.payload?.user_message) {
          if (optimisticUserMessage) optimisticUserMessage.dataset.messageId = String(error.payload.user_message.id);
          else appendMessage(error.payload.user_message);
          retryRequest = { question, userMessageId: Number(error.payload.user_message.id) };
          showRetryError(error.name === 'AbortError' ? 'This answer took too long.' : error.message, retryRequest);
        } else {
          optimisticUserMessage?.remove();
          showError(error.name === 'AbortError' ? 'This answer took too long. Your question is still here; try again in a moment.' : error.message);
        }
      }
      if (requestConversationId === null || currentConversationId === requestConversationId) status.textContent = '';
    } finally {
      window.clearTimeout(requestTimeout);
      sending = false;
      sendButton.disabled = false;
      questionInput.focus();
    }
  });

  transcript.addEventListener('click', (event) => {
    const suggestion = event.target.closest('[data-suggestion]');
    if (!suggestion) return;
    questionInput.value = suggestion.dataset.suggestion;
    composer.requestSubmit();
  });

  renameButton.addEventListener('click', async () => {
    if (!currentConversationId) return;
    const nextTitle = window.prompt('Rename conversation', title.textContent)?.trim();
    if (!nextTitle || nextTitle === title.textContent) return;
    try {
      showError('');
      const conversation = await request(`${apiBase}/${currentConversationId}`, {
        method: 'PATCH',
        body: JSON.stringify({ title: nextTitle }),
      });
      setCurrentConversation(conversation);
      await refreshConversations();
    } catch (error) {
      showError(error.message);
    }
  });

  deleteButton.addEventListener('click', async () => {
    if (!currentConversationId || !window.confirm('Delete this conversation and all its messages?')) return;
    try {
      showError('');
      await request(`${apiBase}/${currentConversationId}`, { method: 'DELETE' });
      await refreshConversations();
      if (conversations.length) await loadConversation(conversations[0].id);
      else {
        setCurrentConversation(null);
        renderMessages([]);
      }
    } catch (error) {
      showError(error.message);
    }
  });

  (async () => {
    try {
      await refreshConversations();
      if (currentConversationId) await loadConversation(currentConversationId);
    } catch (error) {
      showError(error.message);
    }
  })();
})();
