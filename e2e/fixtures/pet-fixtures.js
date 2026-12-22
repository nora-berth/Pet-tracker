import { randomUUID } from 'node:crypto';
import { test as authTest } from './auth-fixtures.js';
import { createPetViaAPI, createVaccinationViaAPI, deletePetViaAPI } from '../helpers/api-helpers.js';

const isoDate = (daysFromToday) => {
  const date = new Date();
  date.setDate(date.getDate() + daysFromToday);
  return date.toISOString().slice(0, 10);
};

/**
 * Extends auth fixtures with testPet fixture
 * Provides: testUser, authenticatedPage, testPet, petWithVaccinationDue
 */
export const test = authTest.extend({
  testPet: async ({ testUser }, use) => {
    // Setup: Create pet using testUser's token
    const pet = await createPetViaAPI({
      name: `TestPet_${Date.now()}_${randomUUID().slice(0, 8)}`,
      species: 'dog',
      breed: 'Test Breed',
    }, testUser.token);

    await use(pet);

    // Teardown: Delete using same user's token
    try {
      await deletePetViaAPI(pet.id, testUser.token);
    } catch (error) {
      console.log(`Cleanup failed for pet ${pet.id}:`, error.message);
    }
  },

  /**
   * A pet with one vaccination due in 10 days.
   * Provides { ...pet, vaccination }. Deleting the pet cascades to the vaccination.
   */
  petWithVaccinationDue: async ({ testUser }, use) => {
    const pet = await createPetViaAPI({
      name: `VaxPet_${Date.now()}_${randomUUID().slice(0, 8)}`,
      species: 'cat',
    }, testUser.token);
    const vaccination = await createVaccinationViaAPI({
      pet: pet.id,
      vaccine_name: 'Rabies',
      date_administered: isoDate(-355),
      due_date: isoDate(10),
    }, testUser.token);

    await use({ ...pet, vaccination });

    try {
      await deletePetViaAPI(pet.id, testUser.token);
    } catch (error) {
      console.log(`Cleanup failed for pet ${pet.id}:`, error.message);
    }
  },
});

export { expect } from '@playwright/test';
