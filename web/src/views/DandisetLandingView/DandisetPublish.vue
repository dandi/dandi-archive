<template>
  <div>
    <v-card
      v-if="currentDandiset"
      class="rounded-0 elevation-0"
    >
      <v-dialog
        v-if="showPublishWarningDialog"
        v-model="showPublishWarningDialog"
        persistent
        max-width="60vh"
      >
        <v-card class="pb-3">
          <v-card-title class="text-h5 font-weight-light">
            WARNING
          </v-card-title>
          <v-divider class="my-3" />
          <v-card-text>
            This action will force publish this Dandiset, potentially
            before the owners are prepared to do so.
          </v-card-text>
          <v-card-text>
            Would you like to proceed?
          </v-card-text>

          <v-card-actions>
            <v-btn
              color="error"
              variant="flat"
              @click="publish()"
            >
              Yes
            </v-btn>
            <v-btn
              variant="flat"
              @click="showPublishWarningDialog = false"
            >
              No, take me back
            </v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>
      <v-card-text
        v-if="!publishButtonHidden"
        class="pb-2"
      >
        <v-tooltip
          :disabled="!publishDisabledMessage"
          location="left"
        >
          <template #activator="{ props: tooltipProps }">
            <div v-bind="tooltipProps">
              <v-row
                v-if="showPublishWarning"
                class="text-caption text-error align-center mb-3"
                no-gutters
              >
                <v-col
                  cols="1"
                  class="mr-2"
                >
                  <v-icon color="error">
                    mdi-alert-circle
                  </v-icon>
                </v-col>
                <v-col>
                  <span>
                    As an <span class="font-weight-bold">admin</span>,
                    you may publish Dandisets without being an owner.
                  </span>
                </v-col>
              </v-row>
              <div class="text-center">
                <v-dialog
                  v-model="showPublishChecklistDialog"
                  width="900"
                >
                  <template #activator="{ props: dialogProps }">
                    <v-btn
                      block
                      :color="showPublishWarning ? 'error' : 'success'"
                      class="justify-start"
                      variant="flat"
                      :disabled="publishButtonDisabled"
                      prepend-icon="mdi-upload"
                      v-bind="dialogProps"
                    >
                      Publish
                    </v-btn>
                  </template>

                  <v-card>
                    <v-card-title class="text-h5 bg-grey-lighten-2">
                      Publish Checklist
                    </v-card-title>

                    <v-card-text>
                      <div>
                        <span class="text-body-1 font-weight-bold">
                          For best results, please check the following
                          items before you publish:
                        </span>
                        <!-- Note: this is safe as we aren't rendering any user-generated input -->
                        <!-- eslint-disable vue/no-v-html -->
                        <p
                          v-for="(item, i) in PUBLISH_CHECKLIST"
                          :key="`checklist_item_${i}`"
                          class="text-body-2 my-1"
                          v-html="`${i+1}. ${item}`"
                        />
                        <!-- eslint-enable vue/no-v-html -->
                      </div>
                    </v-card-text>

                    <v-divider />

                    <v-card-actions class="justify-end">
                      <v-btn
                        color="dropzone"
                        variant="flat"
                        @click="showPublishChecklistDialog = false"
                      >
                        Cancel
                      </v-btn>
                      <v-btn
                        :color="showPublishWarning ? 'error' : 'success'"
                        variant="flat"
                        @click="showReleaseNotesDialog"
                      >
                        Continue
                        <v-icon>
                          mdi-arrow-right
                        </v-icon>
                      </v-btn>
                    </v-card-actions>
                  </v-card>
                </v-dialog>

                <v-dialog
                  v-model="showReleaseNotesDialogVisible"
                  width="600"
                >
                  <v-card>
                    <v-card-title class="text-h5 bg-grey-lighten-2">
                      Release Notes (Optional)
                    </v-card-title>

                    <v-card-text class="pt-4">
                      <p class="text-body-2 mb-4">
                        Provide a brief description of changes in this release.
                        This will help users understand what's new or different in this version.
                      </p>
                      <v-textarea
                        v-model="releaseNotes"
                        label="Release Notes"
                        placeholder="Enter release notes here..."
                        rows="6"
                        variant="outlined"
                        counter="5000"
                        maxlength="5000"
                        hint="Optional: Describe the changes, improvements, or fixes in this release"
                        persistent-hint
                      />
                      <v-alert
                        v-if="containsZarr"
                        type="warning"
                        variant="tonal"
                        density="compact"
                        class="mt-4 text-body-2"
                      >
                        This dandiset contains Zarr archives. Once published, they can no longer
                        be modified. Any later changes must be uploaded as a new Zarr archive.
                      </v-alert>
                    </v-card-text>

                    <v-divider />

                    <v-card-actions class="justify-end">
                      <v-btn
                        color="dropzone"
                        variant="flat"
                        @click="cancelReleaseNotes"
                      >
                        Cancel
                      </v-btn>
                      <v-btn
                        :color="showPublishWarning ? 'error' : 'success'"
                        variant="flat"
                        @click="publish"
                      >
                        Publish
                        <v-spacer />
                        <v-progress-circular
                          v-if="isPublishing"
                          indeterminate
                        />
                        <v-icon v-else>
                          mdi-upload
                        </v-icon>
                      </v-btn>
                    </v-card-actions>
                  </v-card>
                </v-dialog>
              </div>
            </div>
          </template>
          <span>{{ publishDisabledMessage }}</span>
        </v-tooltip>
      </v-card-text>

      <DandisetValidationErrors
        :dandiset="currentDandiset"
        :is-owner="isOwner"
      />
    </v-card>
    <v-divider />
    <v-card class="rounded-0 elevation-0">
      <v-card-title>
        Versions
      </v-card-title>
      <v-card-text>
        <v-list class="border pa-0 rounded">
          <v-list-item
            v-for="(version, i) in allVersions"
            :key="i"
            :class="'opacity-100 ' + (i === (allVersions?.length || 0) - 1 ? 'border-b-0' : 'border-b')"
            @click="setVersion(version)"
          >
            <div class="d-flex align-center justify-space-between ga-2">
              <div
                class="d-flex align-center"
                style="min-width: 0"
              >
                <v-icon
                  v-if="version.version === currentDandiset?.version"
                  class="mr-1 flex-shrink-0"
                  size="small"
                  color="primary"
                >
                  mdi-arrow-right-thick
                </v-icon>
                <div style="min-width: 0">
                  <v-list-item-title
                    class="text-truncate"
                    :class="currentDandiset?.version === version.version ? 'font-weight-bold' : ''"
                  >
                    {{ version?.version.toUpperCase() || '' }}
                  </v-list-item-title>
                  <v-list-item-subtitle class="text-caption">
                    {{ version ? formatDate(version.modified) : '' }}
                  </v-list-item-subtitle>
                </div>
              </div>
              <v-tooltip
                v-if="version.release_notes"
                text="View release notes"
                location="top"
              >
                <template #activator="{ props: tooltipProps }">
                  <v-btn
                    v-bind="tooltipProps"
                    icon="mdi-text-box-outline"
                    variant="text"
                    size="x-small"
                    class="flex-shrink-0"
                    @click.stop="showVersionReleaseNotes(version)"
                  />
                </template>
              </v-tooltip>
            </div>
          </v-list-item>
        </v-list>
        <v-empty-state
          v-if="!publishedVersions?.length"
          class="pa-8 ga-2 border border-dashed rounded my-4 text-grey"
          text="There are no published versions. When a version gets published, it will appear here."
          icon="mdi-information-slab-circle-outline"
          color="grey-lighten-1"
          size="24px"
        />
      </v-card-text>
    </v-card>

    <v-dialog
      v-model="showReleaseNotesViewDialog"
      width="600"
    >
      <v-card>
        <v-card-title class="text-h5 bg-grey-lighten-2">
          Release Notes - {{ selectedVersionForNotes?.version.toUpperCase() }}
        </v-card-title>

        <v-card-text class="pt-4">
          <p class="text-body-2 mb-2 text-grey-darken-1">
            {{ formatDate(selectedVersionForNotes?.modified || '') }}
          </p>
          <p class="text-body-1 text-pre-wrap">
            {{ selectedVersionForNotes?.release_notes }}
          </p>
        </v-card-text>

        <v-divider />

        <v-card-actions class="justify-end">
          <v-btn
            color="primary"
            variant="flat"
            @click="showReleaseNotesViewDialog = false"
          >
            Close
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
    <v-snackbar
      :model-value="!!publishError"
      @update:model-value="publishError = ''"
    >
      {{ publishError }}
    </v-snackbar>
    <v-snackbar :model-value="!!newlyPublishedVersion">
      Publish complete.
      <template #actions>
        <v-btn
          color="info"
          variant="text"
          @click="navigateToPublishedVersion"
        >
          Go to published dandiset
        </v-btn>
      </template>
    </v-snackbar>
  </div>
</template>

<script setup lang="ts">
import type { ComputedRef } from 'vue';
import {
  onUnmounted,
  onMounted,
  computed,
  ref,
  watchEffect,
} from 'vue';

import axios from 'axios';
import moment from 'moment';

import type { RouteLocationRaw } from 'vue-router';
import { useRoute } from 'vue-router';

import { dandiRest, loggedIn as loggedInFunc, user } from '@/rest';
import { useDandisetStore } from '@/stores/dandiset';
import router from '@/router';
import type { User, Version } from '@/types';
import { draftVersion as draftVersionName } from '@/utils/constants';
import { useLandingAnchor } from '@/utils/landingAnchor';
import DandisetValidationErrors from './DandisetValidationErrors.vue';


const PUBLISH_CHECKLIST = [
  'A descriptive title (e.g., <span class="font-italic">Data related to foraging behavior in bees</span> rather than <span class="font-italic">Smith et al 2022</span>)',
  'A clear, informative description that is helpful for other neuroscientists',
  'A reference to a protocol in protocols.io detailing how you collected the data (this can also be another publication added as a resource)',
  'A reference to an ethics protocol number if you are working with an Institutional Review Board on this study',
  'Funding information (DANDI treats funding agencies as contributors, so you can add multiple contributing institutions as needed. If you are the funder, you can add a new contributor of type "organization", uncheck "include contributor in citation", set the role as "dcite:Funder", and include the relevant award information)',
  'References to code in GitHub, related publications, etc.',
];

// Sort versions from most recently modified to least recently modified.
// The DRAFT version is always the first element when present.
function sortVersions(v1: Version, v2: Version): number {
  // Always put draft first
  if (v1.version === draftVersionName || v1.version > v2.version) {
    return -1;
  }
  if (v1.version < v2.version) {
    return 1;
  }
  return 0;
}

const props = defineProps({
  userCanModifyDandiset: {
    type: Boolean,
    required: true,
  },
});
const route = useRoute();
const store = useDandisetStore();

const currentDandiset = computed(() => store.dandiset);

const publishedVersions = computed(() => store.publishedVersions?.toSorted(sortVersions));
const allVersions = computed(() => store.versions?.toSorted(sortVersions));

const loggedIn: ComputedRef<boolean> = computed(loggedInFunc);

const isOwner: ComputedRef<boolean> = computed(
  () => !!(store.owners?.find(
    (owner: User) => owner.username === user.value?.username,
  )),
);

// true if the dandiset is being published due to the user
// clicking the publish button on this page
const isPublishing = ref(false);
// The version that resulted from the recent publish, if applicable
const newlyPublishedVersion = ref('');

// The reason the most recent publish request was rejected, if applicable
const publishError = ref('');

// Publishing makes any zarr archives in the dandiset immutable, so the user is warned beforehand
const containsZarr = ref(false);
watchEffect(async () => {
  if (currentDandiset.value) {
    const { identifier } = currentDandiset.value.dandiset;
    const { version } = currentDandiset.value;
    const res = await dandiRest.assets(
      identifier,
      version,
      { params: { zarr: true, page_size: 1 } },
    );

    containsZarr.value = res !== null && res.count > 0;
  }
});

const publishDisabledMessage: ComputedRef<string> = computed(() => {
  if (!loggedIn.value) {
    return 'You must be logged in to edit.';
  }
  if ((isOwner.value || user.value?.admin) && store.dandiset?.version !== draftVersionName) {
    return 'Only draft versions can be published.';
  }
  if (!props.userCanModifyDandiset && !user.value?.admin) {
    return 'You do not have permission to edit this dandiset.';
  }
  if (currentDandiset.value?.status === 'Pending') {
    return 'This dandiset has not yet been validated.';
  }
  if (currentDandiset.value?.status === 'Validating') {
    return 'Currently validating this dandiset.';
  }
  if (currentDandiset.value?.status === 'Published') {
    return 'No changes since last publish.';
  }
  if (currentDandiset.value?.dandiset.embargo_status === 'UNEMBARGOING') {
    return 'This dandiset is being unembargoed, please wait.';
  }
  if (isPublishing.value) {
    return 'This dandiset is being published, please wait.';
  }
  return '';
});

let timer: number | undefined;
onMounted(() => {
  timer = window.setInterval(async () => {
  // When a dandiset is being published, poll the server to check if it's finished
    if (isPublishing.value && currentDandiset.value) {
      const { identifier } = currentDandiset.value.dandiset!;
      const { version } = currentDandiset.value;
      const dandiset = await dandiRest.specificVersion(identifier, version);

      if (dandiset?.status === 'Published') {
      // re-fetch current dandiset so it includes the newly published version
        await store.fetchDandiset({ identifier, version });
        await store.fetchDandisetVersions({ identifier });

        newlyPublishedVersion.value = publishedVersions.value![0].version;

        isPublishing.value = false;
      }
    }
  }, 2000);
});
onUnmounted(() => {
  if (timer === undefined) {
    throw Error('Invalid timer value');
  }
  window.clearInterval(timer);
});



const publishButtonDisabled = computed(() => !!(
  currentDandiset.value?.version_validation_errors.length
      || currentDandiset.value?.asset_validation_errors.length
      || currentDandiset.value?.dandiset.embargo_status !== 'OPEN'
      || publishDisabledMessage.value
));

const publishButtonHidden: ComputedRef<boolean> = computed(() => {
  if (!store.owners) {
    return true;
  }
  // always show the publish button to admins
  if (user.value?.admin) {
    return false;
  }
  // otherwise, only show it when the logged in user is an owner
  return !isOwner.value;
});

// Show warning message above publish button if user
// is an admin but not an owner of the dandiset
const showPublishWarning: ComputedRef<boolean> = computed(
  () => !!(!publishButtonDisabled.value && user.value?.admin && !isOwner.value),
);

const showPublishWarningDialog = ref(false);

const showPublishChecklistDialog = ref(false);
const showReleaseNotesDialogVisible = ref(false);
const releaseNotes = ref('');
const showReleaseNotesViewDialog = ref(false);
const selectedVersionForNotes = ref<Version | null>(null);

// #release-notes=<version> shows that version's release notes, and opening or closing
// them updates the URL. The anchor waits for the version list to load.
const { syncDialog } = useLandingAnchor();
syncDialog(showReleaseNotesViewDialog, 'release-notes', {
  value: () => selectedVersionForNotes.value?.version,
  accept: (version) => {
    const match = allVersions.value?.find((v) => v.version === version && v.release_notes);
    if (match) {
      selectedVersionForNotes.value = match;
    }
    return !!match;
  },
  ready: () => allVersions.value,
});

function formatDate(date: string): string {
  return moment(date).format('ll');
}

function setVersion({ version }: Version) {
  const identifier = currentDandiset.value?.dandiset.identifier;

  if (!identifier) {
    return;
  }

  if (route.params.version !== version) {
    router.replace({
      ...route,
      params: {
        ...route.params,
        version,
      },
    } as RouteLocationRaw);

    store.fetchDandiset({
      identifier: currentDandiset.value?.dandiset.identifier,
      version,
    });
  }
}

function showReleaseNotesDialog() {
  showPublishChecklistDialog.value = false;
  showReleaseNotesDialogVisible.value = true;
}
function cancelReleaseNotes() {
  showReleaseNotesDialogVisible.value = false;
  releaseNotes.value = '';
}

async function publish() {
  if (currentDandiset.value) {
    // If user is an admin but not an owner, display the warning dialog before publishing
    if (showPublishWarning.value && !showPublishWarningDialog.value) {
      showPublishWarningDialog.value = true;
      return;
    }

    showPublishChecklistDialog.value = false;
    showReleaseNotesDialogVisible.value = false;
    showPublishWarningDialog.value = false;

    isPublishing.value = true;
    try {
      const { version } = await dandiRest.publish(
        currentDandiset.value.dandiset.identifier,
        releaseNotes.value || undefined,
      );
      newlyPublishedVersion.value = version;
      releaseNotes.value = ''; // Clear release notes after successful publish
    } catch (e) {
      // A 423: Locked error means that the dandiset is currently undergoing publishing, so
      // keep waiting for that publish to complete.
      if (axios.isAxiosError(e) && e.response?.status === 423) {
        publishError.value = 'This dandiset is already being published. Please wait for publishing to complete.';
        return;
      }

      isPublishing.value = false;
      // Any other rejection (e.g. a 409 if the dandiset contains zarr archives which haven't
      // finished ingesting) is explained by the message the server responds with.
      if (axios.isAxiosError(e) && typeof e.response?.data === 'string' && e.response.status < 500) {
        publishError.value = e.response.data;
      } else {
        throw e;
      }
    }
  }
}

function showVersionReleaseNotes(version: Version) {
  selectedVersionForNotes.value = version;
  showReleaseNotesViewDialog.value = true;
}

function navigateToPublishedVersion() {
  const { identifier } = currentDandiset.value!.dandiset;
  const version = newlyPublishedVersion.value;

  // reset these for the new version
  isPublishing.value = false;
  newlyPublishedVersion.value = '';

  // navigate to the newly published version
  router.push({
    name: 'dandisetLanding',
    params: { identifier, version },
  });
}

</script>
