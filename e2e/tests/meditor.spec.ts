import { test, expect, type Page } from "@playwright/test";
import { clientUrl, gotoAndLogin } from "../utils.ts";

const licenseField = (page: Page) => page.locator(".v-select").filter({
  has: page.getByText("License", { exact: true }),
});

const expectMissingLicense = async (page: Page) => {
  await expect(licenseField(page).getByText("required information")).toBeVisible();
};

const contributorErrorBadge = (page: Page) =>
  page.getByRole("tab", { name: /^Dandiset contributors/ }).locator(".v-badge__badge");

const expectMissingContributors = async (page: Page) => {
  await expect(contributorErrorBadge(page)).toBeVisible();
};

const expectInvalidLicense = async (page: Page) => {
  await expect(licenseField(page).getByText("must be equal to one of the")).toBeVisible();
};

const expectTitleTooLong = async (page: Page) => {
  const titleField = page.locator(".v-input").filter({ has: page.getByLabel("Dandiset title") });
  await expect(titleField.getByText("must NOT be longer than 150 characters")).toBeVisible();
};

const validationCases: Record<string, ((page: Page) => Promise<void>)[]> = {
  "000003": [],
  "000018": [expectMissingLicense],
  "000024": [expectMissingContributors, expectMissingLicense],
  "000071": [expectMissingContributors],
  "000106": [expectInvalidLicense],
  "000107": [expectInvalidLicense, expectMissingContributors],
  "000362": [expectTitleTooLong],
};

test.describe("Meditor validation", () => {
  test.beforeEach(async ({ page }) => gotoAndLogin(page));

  for (const [dandisetId, checkErrors] of Object.entries(validationCases)) {
    test(`validates draft ${dandisetId} when opened`, async ({ page }) => {
      await page.goto(`${clientUrl}/#/dandiset/${dandisetId}/draft/`);
      await page.getByText("Metadata", { exact: true }).click();
      const validationIcon = page.getByRole("dialog").locator(".v-card-actions > i");

      if (checkErrors.length > 0) {
        for (const checkError of checkErrors) {
          await checkError(page);
        }
        await expect(validationIcon).toHaveClass(/mdi-alert-circle/);
      } else {
        await expect(validationIcon).toHaveClass(/mdi-checkbox-marked-circle/);
        await expect(contributorErrorBadge(page)).toBeHidden();
      }
    });
  }
});

test.describe("Meditor read-only access", () => {
  test("anonymous user does not see Add Item button on Contributors tab", async ({ page }) => {
    await page.goto(`${clientUrl}/#/dandiset/000003/draft/`);
    await page.getByText("Metadata", { exact: true }).click();
    await page.getByRole("tab", { name: "Dandiset contributors" }).click();

    await expect(page.getByRole("button", { name: "Add Item" })).toHaveCount(0);
  });
});
