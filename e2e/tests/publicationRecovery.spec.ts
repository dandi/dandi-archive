import { errors as playwrightErrors, expect, test } from "@playwright/test";
import { clientUrl, dismissCookieBanner, gotoAndLogin } from "../utils.ts";

test("shows the publication error after a draft recovers", async ({ page }) => {
  // Use the seeded draft and stub only publication and its status responses.
  // The async integration suite covers the worker and database transition.
  const draft = "/dandisets/000003/versions/draft/";
  const info = `${draft}info/`;
  const publish = `${draft}publish/`;
  const errorMessage = "The archive encountered an error while publishing this Dandiset.";
  const errors: Error[] = [];
  page.on("pageerror", (error) => errors.push(error));

  await gotoAndLogin(page);
  let draftStatus = "Valid";
  await page.route(`**${publish}`, async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    draftStatus = "Publishing";
    await route.fulfill({
      status: 202,
      headers: { "access-control-allow-origin": clientUrl },
    });
  });
  await page.route(`**${info}`, async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    const version = await response.json();
    expect(version.version).toBe("draft");
    expect(version.dandiset.identifier).toBe("000003");
    await route.fulfill({
      response,
      json: {
        ...version,
        status: draftStatus,
        asset_validation_errors: [],
        version_validation_errors: draftStatus === "Invalid"
          ? [{ field: "", message: errorMessage }]
          : [],
      },
    });
  });

  await page.goto(`${clientUrl}/dandiset/000003/draft`);
  await dismissCookieBanner(page);
  const publishButton = page.getByRole("button", { name: "Publish", exact: true });
  await publishButton.click();
  await page.getByRole("dialog").getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Publish", exact: true }).click();

  // The fixture admin does not own the seeded draft.
  const accepted = page.waitForResponse((response) =>
    response.url().endsWith(publish) && response.request().method() === "POST");
  const publishing = page.waitForResponse(async (response) =>
    response.url().endsWith(info) && (await response.json()).status === "Publishing");
  await page.getByRole("dialog").getByRole("button", { name: "Yes", exact: true }).click();
  expect((await accepted).status()).toBe(202);
  expect((await publishing).status()).toBe(200);
  // The tooltip belongs to the disabled button's wrapper.
  const waitingNotice = page.getByText("This dandiset is being published, please wait.", { exact: true });
  await publishButton.locator("..").hover();
  await expect(waitingNotice).toBeVisible();

  const recovered = page.waitForResponse(async (response) =>
    response.url().endsWith(info) && (await response.json()).status === "Invalid");
  draftStatus = "Invalid";
  expect((await recovered).status()).toBe(200);

  const errorNotice = page.getByText("This Dandiset has 1 metadata validation error(s).", { exact: true });
  let missingNotice = false;
  try {
    await errorNotice.waitFor({ state: "visible", timeout: 5000 });
  } catch (error) {
    if (!(error instanceof playwrightErrors.TimeoutError)) throw error;
    await expect(errorNotice).toHaveCount(0);
    await expect(waitingNotice).toBeVisible();
    missingNotice = true;
  }

  await expect(page.getByText("Publish complete.")).not.toBeVisible();
  if (!missingNotice) {
    await expect(waitingNotice).not.toBeVisible();
    await errorNotice.click();
    await expect(page.getByRole("dialog").getByText(errorMessage)).toBeVisible();
  }
  expect(errors).toEqual([]);

  test.fail(true, "dandi/dandi-archive#2966: the publication poll ignores an Invalid draft");
  expect(missingNotice).toBe(false);
});
