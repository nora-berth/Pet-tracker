export class NavComponent {
  constructor(page) {
    this.logoutButton = page.getByRole('button', { name: /logout/i });
    this.myPetsLink = page.getByRole('link', { name: 'My Pets' });
    this.assistantLink = page.getByRole('link', { name: 'Pet Assistant' });

    this.welcomeText = (username) => page.getByText(`Welcome, ${username}`);
  }

  async logout() {
    await this.logoutButton.click();
  }

  async openAssistant() {
    await this.assistantLink.click();
  }
}
