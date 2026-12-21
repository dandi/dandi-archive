import { expect, test, type Page } from "@playwright/test";
import { clientUrl } from "../utils.ts";

const DANDISET_ID = "000003";
const ATLAS = { key: "test_atlas", name: "Test Atlas" };

/**
 * Report the given instance name from /api/info/, whatever the API server is configured as.
 * The menu decides what to list from it: "DANDI" is production, "DANDI-SANDBOX" the sandbox.
 */
async function stubInstanceName(page: Page, instanceName: string) {
  await page.route(/\/api\/info\/$/, async (route) => {
    const response = await route.fetch();
    const info = await response.json();
    info.instance_config.instance_name = instanceName;
    return route.fulfill({ response, json: info });
  });
}

/**
 * Serve the DANDI Atlas index, which the menu fetches on the production instance, so the
 * request never leaves the test. `dandisets` are the identifiers the atlas has indexed.
 */
async function stubAtlasIndex(page: Page, dandisets: string[]) {
  await page.route(/atlases_index\.json$/, (route) => route.fulfill({
    json: { atlases: [{ ...ATLAS, dandisets }] },
  }));
}

async function openMenu(page: Page) {
  // The draft version is named so the links are the same whether or not the server
  // has a published version of the dandiset.
  await page.goto(`${clientUrl}/dandiset/${DANDISET_ID}/draft`);
  await page.locator("#external-dandiset-services").click();
  // Neurosift is always listed, so once it is visible the menu has rendered
  await expect(page.getByRole("link", { name: "Neurosift" })).toBeVisible();
}

test.describe("dandiset \"Open with\" menu", async () => {
  test("lists Neurosift with the dandiset and its version", async ({ page }) => {
    await stubInstanceName(page, "DANDI");
    await stubAtlasIndex(page, []);
    await openMenu(page);

    const link = page.getByRole("link", { name: "Neurosift" });
    await expect(link).toHaveAttribute(
      "href",
      `https://neurosift.app/dandiset/${DANDISET_ID}?dandisetVersion=draft`,
    );
    await expect(link).toHaveAttribute("target", "_blank");
  });

  test("tells Neurosift to read from the sandbox on the sandbox instance", async ({ page }) => {
    await stubInstanceName(page, "DANDI-SANDBOX");
    await openMenu(page);

    await expect(page.getByRole("link", { name: "Neurosift" })).toHaveAttribute(
      "href",
      `https://neurosift.app/dandiset/${DANDISET_ID}?dandisetVersion=draft&staging=1`,
    );
  });

  test("lists DANDI Atlas for a dandiset the atlas has indexed", async ({ page }) => {
    await stubInstanceName(page, "DANDI");
    await stubAtlasIndex(page, [DANDISET_ID]);
    await openMenu(page);

    await expect(page.getByRole("link", { name: "DANDI Atlas" })).toHaveAttribute(
      "href",
      `https://atlas.dandiarchive.org/?atlas=${ATLAS.key}#dandiset=${DANDISET_ID}`,
    );
  });

  test("does not list DANDI Atlas for a dandiset the atlas has not indexed", async ({ page }) => {
    await stubInstanceName(page, "DANDI");
    await stubAtlasIndex(page, ["999999"]);
    const indexRequest = page.waitForResponse(/atlases_index\.json$/);
    await openMenu(page);
    // Wait for the lookup to finish, so an entry that is merely late is not counted as absent
    await indexRequest;

    await expect(page.getByRole("link", { name: "DANDI Atlas" })).toHaveCount(0);
  });

  test("does not look the dandiset up in DANDI Atlas on another instance", async ({ page }) => {
    await stubInstanceName(page, "DANDI-SANDBOX");
    let indexRequested = false;
    await page.route(/atlases_index\.json$/, (route) => {
      indexRequested = true;
      return route.fulfill({ json: { atlases: [{ ...ATLAS, dandisets: [DANDISET_ID] }] } });
    });
    await openMenu(page);

    await expect(page.getByRole("link", { name: "DANDI Atlas" })).toHaveCount(0);
    expect(indexRequested).toBe(false);
  });

  test("disables the AI metadata editor for a visitor who cannot edit the dandiset", async ({ page }) => {
    await stubInstanceName(page, "DANDI");
    await stubAtlasIndex(page, []);
    await openMenu(page);

    const editor = page.locator(".v-list-item").filter({ hasText: "AI Metadata Editor" });
    await expect(editor).toBeVisible();
    await expect(editor).toHaveClass(/v-list-item--disabled/);
    await expect(editor).not.toHaveAttribute("href");
  });
});
