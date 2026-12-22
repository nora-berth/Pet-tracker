export class AssistantPage {
  constructor(page) {
    this.page = page;

    this.heading = page.getByRole('heading', { name: 'Pet Assistant', level: 2 });
    this.disclaimer = page.getByText(/not veterinary advice/i);

    // Conversation
    this.conversation = page.getByRole('log', { name: 'Conversation' });
    this.userMessages = this.conversation.getByRole('article', { name: 'You' });
    this.assistantMessages = this.conversation.getByRole('article', { name: 'Pet Assistant' });
    this.thinkingIndicator = page.getByRole('status');
    this.errorAlert = page.getByRole('alert');

    // Input
    this.questionField = page.getByLabel('Ask about your pets');
    this.sendButton = page.getByRole('button', { name: 'Send' });
    this.newChatButton = page.getByRole('button', { name: 'New chat' });

    this.suggestionButton = (text) => page.getByRole('button', { name: text });
    this.lastAssistantMessage = () => this.assistantMessages.last();
  }

  async goto() {
    await this.page.goto('/assistant');
  }

  async ask(question) {
    await this.questionField.fill(question);
    await this.sendButton.click();
  }

  async askSuggestion(text) {
    await this.suggestionButton(text).click();
  }

  async startNewChat() {
    await this.newChatButton.click();
  }
}
