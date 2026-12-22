import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AssistantChat from './AssistantChat';
import { MAX_HISTORY, SUGGESTIONS, errorMessage, sourcesLabel, trimHistory } from './assistantUtils';
import * as api from '../../services/api';

const reply = (text, toolCalls = []) => ({
  data: { reply: text, stop_reason: 'end_turn', tool_calls: toolCalls },
});
const httpError = (status) => Object.assign(new Error(`HTTP ${status}`), { response: { status, data: {} } });

const input = () => screen.getByLabelText('Ask about your pets');
const sendButton = () => screen.getByRole('button', { name: 'Send' });
const conversation = () => screen.getByRole('log', { name: 'Conversation' });

describe('AssistantChat Component', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('shows the empty state with suggestions and a disclaimer', () => {
    // Arrange / Act
    render(<AssistantChat />);

    // Assert
    expect(screen.getByRole('heading', { name: 'Pet Assistant' })).toBeInTheDocument();
    expect(screen.getByText(/not veterinary advice/i)).toBeInTheDocument();
    SUGGESTIONS.forEach((suggestion) => {
      expect(screen.getByRole('button', { name: suggestion })).toBeInTheDocument();
    });
  });

  it('disables Send until a non-blank question is typed', async () => {
    // Arrange
    const user = userEvent.setup();
    render(<AssistantChat />);

    // Act / Assert
    expect(sendButton()).toBeDisabled();
    await user.type(input(), '   ');
    expect(sendButton()).toBeDisabled();
    await user.type(input(), 'Hi');
    expect(sendButton()).toBeEnabled();
  });

  it('sends the question and shows the reply with the data it checked', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi
      .spyOn(api.assistantAPI, 'send')
      .mockResolvedValue(reply('You have 2 pets: Bella and Max.', [
        { name: 'list_pets', input: {}, is_error: false },
      ]));
    render(<AssistantChat />);

    // Act
    await user.type(input(), 'What pets do I have?');
    await user.click(sendButton());

    // Assert
    expect(send).toHaveBeenCalledWith([{ role: 'user', content: 'What pets do I have?' }]);
    const log = conversation();
    expect(within(log).getByRole('article', { name: 'You' })).toHaveTextContent('What pets do I have?');
    const answer = await within(log).findByRole('article', { name: 'Pet Assistant' });
    expect(answer).toHaveTextContent('You have 2 pets: Bella and Max.');
    expect(answer).toHaveTextContent('Checked: your pets');
    expect(input()).toHaveValue('');
  });

  it('shows a thinking indicator and locks the input while waiting', async () => {
    // Arrange
    const user = userEvent.setup();
    let resolve;
    vi.spyOn(api.assistantAPI, 'send').mockImplementation(
      () => new Promise((r) => { resolve = r; })
    );
    render(<AssistantChat />);

    // Act
    await user.type(input(), 'Any vaccines due?');
    await user.click(sendButton());

    // Assert
    expect(screen.getByRole('status')).toHaveTextContent('Pet Assistant is thinking…');
    expect(input()).toBeDisabled();
    expect(sendButton()).toBeDisabled();
    expect(screen.getByRole('button', { name: 'New chat' })).toBeDisabled();

    resolve(reply('None are due.'));
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
    expect(input()).toBeEnabled();
  });

  it('sends the whole conversation on follow-up questions', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi
      .spyOn(api.assistantAPI, 'send')
      .mockResolvedValueOnce(reply('Bella is your dog.', [{ name: 'list_pets', input: {}, is_error: false }]))
      .mockResolvedValueOnce(reply('She weighs 12 kg.'));
    render(<AssistantChat />);

    // Act
    await user.type(input(), 'Tell me about Bella');
    await user.click(sendButton());
    await screen.findByText('Bella is your dog.');
    await user.type(input(), 'How much does she weigh?');
    await user.click(sendButton());
    await screen.findByText('She weighs 12 kg.');

    // Assert: tool details stay in the UI and are not sent back to the server
    expect(send).toHaveBeenLastCalledWith([
      { role: 'user', content: 'Tell me about Bella' },
      { role: 'assistant', content: 'Bella is your dog.' },
      { role: 'user', content: 'How much does she weigh?' },
    ]);
  });

  it('trims surrounding whitespace from the question', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi.spyOn(api.assistantAPI, 'send').mockResolvedValue(reply('Hi!'));
    render(<AssistantChat />);

    // Act
    await user.type(input(), '   hello   ');
    await user.click(sendButton());

    // Assert
    expect(send).toHaveBeenCalledWith([{ role: 'user', content: 'hello' }]);
  });

  it('sends with Enter and adds a new line with Shift+Enter', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi.spyOn(api.assistantAPI, 'send').mockResolvedValue(reply('Ok.'));
    render(<AssistantChat />);

    // Act
    await user.type(input(), 'line one{Shift>}{Enter}{/Shift}line two');

    // Assert
    expect(send).not.toHaveBeenCalled();
    expect(input()).toHaveValue('line one\nline two');

    // Act
    await user.keyboard('{Enter}');

    // Assert
    expect(send).toHaveBeenCalledWith([{ role: 'user', content: 'line one\nline two' }]);
  });

  it('asks a suggested question when a suggestion is clicked', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi.spyOn(api.assistantAPI, 'send').mockResolvedValue(reply('Bella and Max.'));
    render(<AssistantChat />);

    // Act
    await user.click(screen.getByRole('button', { name: SUGGESTIONS[0] }));

    // Assert
    expect(send).toHaveBeenCalledWith([{ role: 'user', content: SUGGESTIONS[0] }]);
    expect(await screen.findByText('Bella and Max.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: SUGGESTIONS[1] })).not.toBeInTheDocument();
  });

  it.each([
    [429, "You're sending messages too quickly. Please wait a minute and try again."],
    [503, 'Pet Assistant is not available right now.'],
    [502, 'Pet Assistant is busy. Please try again in a moment.'],
  ])('shows an error for HTTP %i and restores the question for retry', async (status, message) => {
    // Arrange
    const user = userEvent.setup();
    vi.spyOn(api.assistantAPI, 'send').mockRejectedValue(httpError(status));
    render(<AssistantChat />);

    // Act
    await user.type(input(), 'What pets do I have?');
    await user.click(sendButton());

    // Assert
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(within(conversation()).queryByRole('article')).not.toBeInTheDocument();
    expect(input()).toHaveValue('What pets do I have?');
  });

  it('keeps earlier messages when a follow-up fails, and clears the error on retry', async () => {
    // Arrange
    const user = userEvent.setup();
    const send = vi
      .spyOn(api.assistantAPI, 'send')
      .mockResolvedValueOnce(reply('First answer.'))
      .mockRejectedValueOnce(new Error('Network Error'))
      .mockResolvedValueOnce(reply('Second answer.'));
    render(<AssistantChat />);
    await user.type(input(), 'First question');
    await user.click(sendButton());
    await screen.findByText('First answer.');

    // Act: the follow-up fails
    await user.type(input(), 'Second question');
    await user.click(sendButton());

    // Assert
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong. Please try again.');
    expect(within(conversation()).getAllByRole('article')).toHaveLength(2);

    // Act: retry
    await user.click(sendButton());

    // Assert
    expect(await screen.findByText('Second answer.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(send).toHaveBeenLastCalledWith([
      { role: 'user', content: 'First question' },
      { role: 'assistant', content: 'First answer.' },
      { role: 'user', content: 'Second question' },
    ]);
  });

  it('starts a new chat', async () => {
    // Arrange
    const user = userEvent.setup();
    vi.spyOn(api.assistantAPI, 'send').mockResolvedValue(reply('An answer.'));
    render(<AssistantChat />);
    await user.type(input(), 'A question');
    await user.click(sendButton());
    await screen.findByText('An answer.');

    // Act
    await user.click(screen.getByRole('button', { name: 'New chat' }));

    // Assert
    expect(within(conversation()).queryByRole('article')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: SUGGESTIONS[0] })).toBeInTheDocument();
  });

  it('limits the question length', () => {
    // Arrange / Act
    render(<AssistantChat />);

    // Assert
    expect(input()).toHaveAttribute('maxLength', '2000');
  });
});

describe('trimHistory', () => {
  const conversationOf = (length) =>
    Array.from({ length }, (_, i) => ({ role: i % 2 === 0 ? 'user' : 'assistant', content: `m${i}` }));

  it('keeps short conversations unchanged', () => {
    // Arrange
    const messages = conversationOf(5);

    // Act / Assert
    expect(trimHistory(messages)).toEqual(messages);
  });

  it('keeps at most MAX_HISTORY messages and always starts with the user', () => {
    // Arrange: 23 messages ending with the user; the last 20 would start with an assistant message
    const messages = conversationOf(23);

    // Act
    const trimmed = trimHistory(messages);

    // Assert
    expect(trimmed.length).toBeLessThanOrEqual(MAX_HISTORY);
    expect(trimmed[0].role).toBe('user');
    expect(trimmed.at(-1)).toEqual(messages.at(-1));
  });
});

describe('errorMessage', () => {
  it('maps validation errors and unknown failures to friendly text', () => {
    // Arrange / Act / Assert
    expect(errorMessage(httpError(400))).toMatch(/start a new chat/);
    expect(errorMessage(new Error('Network Error'))).toBe('Something went wrong. Please try again.');
  });
});

describe('sourcesLabel', () => {
  it('lists each successful tool once and hides failed calls', () => {
    // Arrange
    const calls = [
      { name: 'get_pet_records', is_error: false },
      { name: 'get_pet_records', is_error: false },
      { name: 'upcoming_vaccinations', is_error: true },
      { name: 'list_pets', is_error: false },
    ];

    // Act / Assert
    expect(sourcesLabel(calls)).toBe('pet records, your pets');
    expect(sourcesLabel([])).toBe('');
  });
});
