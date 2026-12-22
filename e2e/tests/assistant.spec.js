// Pet Assistant E2E tests.
//
// These need the Django server running with the deterministic fake assistant:
//   ASSISTANT_CLIENT=fake python manage.py runserver
// The fake runs the real view, agent loop and tools against the real database. Only the AI model
// is replaced, so the replies are predictable and no API key or money is needed.
// The real model's behaviour is covered by the eval suite (backend/evals/assistant/).

import { test, expect } from '../fixtures/pet-fixtures.js';
import * as allure from 'allure-js-commons';
import { Severity } from 'allure-js-commons';
import { AssistantPage } from '../pages/assistant.page.js';
import { HomePage } from '../pages/home.page.js';
import { NavComponent } from '../pages/nav.component.js';

test.describe('Pet Assistant', () => {
  test.beforeEach(async () => {
    await allure.epic('Pet Tracker');
  });

  test('answers a question about the user\'s own pets', async ({ authenticatedPage: page, testPet }) => {
    await allure.feature('Pet Assistant');
    await allure.story('Ask about my pets');
    await allure.severity(Severity.NORMAL);

    const homePage = new HomePage(page);
    const nav = new NavComponent(page);
    const assistantPage = new AssistantPage(page);

    await test.step('Open the assistant from the navigation bar', async () => {
      await homePage.goto();
      await nav.openAssistant();
      await expect(page).toHaveURL(/\/assistant$/);
      await expect(assistantPage.heading).toBeVisible();
      await expect(assistantPage.disclaimer).toBeVisible();
    });

    await test.step('Ask which pets I have', async () => {
      await assistantPage.ask('What pets do I have?');
    });

    await test.step('See an answer based on my records only', async () => {
      await expect(assistantPage.userMessages).toHaveText(['What pets do I have?']);
      const answer = assistantPage.lastAssistantMessage();
      // Exactly one pet: other users' pets in the same database must not appear.
      await expect(answer).toContainText(`You have 1 pet: ${testPet.name} (dog).`);
      await expect(answer).toContainText('Checked: your pets');
      await expect(assistantPage.thinkingIndicator).toBeHidden();
      await expect(assistantPage.questionField).toHaveValue('');
    });
  });

  test('answers a suggested question about upcoming vaccinations', async ({
    authenticatedPage: page,
    petWithVaccinationDue: pet,
  }) => {
    await allure.feature('Pet Assistant');
    await allure.story('Ask about vaccinations');
    await allure.severity(Severity.NORMAL);

    const assistantPage = new AssistantPage(page);

    await test.step('Open the assistant', async () => {
      await assistantPage.goto();
    });

    await test.step('Pick the vaccinations suggestion', async () => {
      await assistantPage.askSuggestion('Are any vaccinations due soon?');
    });

    await test.step('See the vaccination that is coming up', async () => {
      const answer = assistantPage.lastAssistantMessage();
      await expect(answer).toContainText(
        `${pet.name}: ${pet.vaccination.vaccine_name} due ${pet.vaccination.due_date}`
      );
      await expect(answer).toContainText('Checked: vaccination schedule');
    });
  });

  test('keeps the conversation going and can start over', async ({ authenticatedPage: page, testPet }) => {
    await allure.feature('Pet Assistant');
    await allure.story('Multi-turn conversation and new chat');
    await allure.severity(Severity.MINOR);

    const assistantPage = new AssistantPage(page);

    await test.step('Ask two questions in a row', async () => {
      await assistantPage.goto();
      await assistantPage.ask('What pets do I have?');
      await expect(assistantPage.assistantMessages).toHaveCount(1);
      await assistantPage.ask('Any vaccines due?');
      await expect(assistantPage.assistantMessages).toHaveCount(2);
    });

    await test.step('Both questions and answers are shown in order', async () => {
      await expect(assistantPage.userMessages).toHaveText(['What pets do I have?', 'Any vaccines due?']);
      await expect(assistantPage.assistantMessages.first()).toContainText(testPet.name);
    });

    await test.step('Start a new chat', async () => {
      await assistantPage.startNewChat();
    });

    await test.step('The conversation is cleared', async () => {
      await expect(assistantPage.userMessages).toHaveCount(0);
      await expect(assistantPage.assistantMessages).toHaveCount(0);
      await expect(assistantPage.suggestionButton('What pets do I have?')).toBeVisible();
    });
  });
});
