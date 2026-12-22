import { useEffect, useRef, useState } from 'react';
import { assistantAPI } from '../../services/api';
import { MAX_MESSAGE_CHARS, SUGGESTIONS, errorMessage, sourcesLabel, trimHistory } from './assistantUtils';
import './AssistantChat.css';

function AssistantChat() {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const logRef = useRef(null);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [messages, pending]);

  const send = async (text) => {
    const question = text.trim();
    if (!question || pending) return;

    const previous = messages;
    const history = [...previous, { role: 'user', content: question }];
    setMessages(history);
    setInput('');
    setError(null);
    setPending(true);

    try {
      const payload = trimHistory(history).map(({ role, content }) => ({ role, content }));
      const { data } = await assistantAPI.send(payload);
      setMessages([...history, { role: 'assistant', content: data.reply, toolCalls: data.tool_calls }]);
    } catch (err) {
      // Roll back so the history stays valid (user/assistant alternating) and let them retry.
      setMessages(previous);
      setInput(question);
      setError(errorMessage(err));
    } finally {
      setPending(false);
    }
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    send(input);
  };

  const handleKeyDown = (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      send(input);
    }
  };

  const startNewChat = () => {
    setMessages([]);
    setInput('');
    setError(null);
  };

  return (
    <div className="assistant">
      <div className="assistant-header">
        <h2>Pet Assistant</h2>
        <button
          type="button"
          className="assistant-new-chat"
          onClick={startNewChat}
          disabled={pending || messages.length === 0}
        >
          New chat
        </button>
      </div>
      <p className="assistant-disclaimer">
        Answers are AI-generated from your pets&apos; records and may contain mistakes. They are not
        veterinary advice.
      </p>

      <div className="assistant-log" role="log" aria-label="Conversation" ref={logRef}>
        {messages.length === 0 && (
          <div className="assistant-empty">
            <p>Ask about your pets&apos; weights, vaccinations or vet visits.</p>
            <div className="assistant-suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  className="assistant-suggestion"
                  onClick={() => send(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((message, index) => {
          const sources = message.role === 'assistant' ? sourcesLabel(message.toolCalls) : '';
          return (
            <article
              key={index}
              className={`assistant-message assistant-message--${message.role}`}
              aria-label={message.role === 'user' ? 'You' : 'Pet Assistant'}
            >
              <p className="assistant-message-text">{message.content}</p>
              {sources && <p className="assistant-sources">Checked: {sources}</p>}
            </article>
          );
        })}

        {pending && (
          <p role="status" className="assistant-pending">
            Pet Assistant is thinking…
          </p>
        )}
      </div>

      {error && (
        <p role="alert" className="assistant-error">
          {error}
        </p>
      )}

      <form className="assistant-form" onSubmit={handleSubmit}>
        <label htmlFor="assistant-input">Ask about your pets</label>
        <div className="assistant-input-row">
          <textarea
            id="assistant-input"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="e.g. How much did my dog weigh last month?"
            maxLength={MAX_MESSAGE_CHARS}
            rows={2}
            disabled={pending}
          />
          <button type="submit" className="assistant-send" disabled={pending || !input.trim()}>
            Send
          </button>
        </div>
      </form>
    </div>
  );
}

export default AssistantChat;
