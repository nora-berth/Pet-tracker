// Must match the backend limits (ASSISTANT_MAX_MESSAGES / ASSISTANT_MAX_MESSAGE_CHARS).
export const MAX_HISTORY = 20;
export const MAX_MESSAGE_CHARS = 2000;

export const SUGGESTIONS = [
  'What pets do I have?',
  'Are any vaccinations due soon?',
  'When was the last vet visit?',
];

const TOOL_LABELS = {
  list_pets: 'your pets',
  get_pet_records: 'pet records',
  upcoming_vaccinations: 'vaccination schedule',
};

/**
 * Keep the most recent messages within the backend limit. The history must start with a
 * user message, so drop a leading assistant message left over from trimming.
 */
export function trimHistory(messages, max = MAX_HISTORY) {
  const recent = messages.slice(-max);
  return recent[0]?.role === 'assistant' ? recent.slice(1) : recent;
}

export function errorMessage(error) {
  const status = error?.response?.status;
  if (status === 429) return "You're sending messages too quickly. Please wait a minute and try again.";
  if (status === 503) return 'Pet Assistant is not available right now.';
  if (status === 502) return 'Pet Assistant is busy. Please try again in a moment.';
  if (status === 400) return "That message couldn't be sent. Try a shorter message or start a new chat.";
  return 'Something went wrong. Please try again.';
}

export function sourcesLabel(toolCalls = []) {
  const labels = toolCalls
    .filter((call) => !call.is_error)
    .map((call) => TOOL_LABELS[call.name] ?? call.name);
  return [...new Set(labels)].join(', ');
}
