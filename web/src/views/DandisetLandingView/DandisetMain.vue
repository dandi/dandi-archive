<template>
  <div v-if="currentDandiset && meta && stats">
    <v-card
      class="border-b pa-10"
      color="grey-lighten-5"
      style="box-shadow:0 0 16px rgba(0, 0, 0, .2)"
      flat
      tile
    >
      <v-row>
        <v-col
          :class="['d-flex align-start justify-space-between py-0', { 'flex-wrap': wrapHeaderOnXs }]"
        >
          <div :class="['title-container d-flex align-center', { 'w-100': wrapHeaderOnXs }]">
            <h1 :class="`font-weight-light ${isXsDisplay ? 'text-h6' : ''}`">
              <ShareDialog />
              {{ meta.name }}
            </h1>
          </div>
          <StarButton
            :identifier="currentDandiset.dandiset.identifier"
            :initial-star-count="currentDandiset.dandiset.star_count"
            :initial-is-starred="currentDandiset.dandiset.is_starred"
            class="ml-2 flex-shrink-0"
          />
          <v-chip
            v-if="currentDandiset.version != 'draft'"
            variant="outlined"
            :size="isXsDisplay ? 'small' : undefined"
            :class="['pl-2 flex-shrink-0', isXsDisplay ? 'ml-0 mr-2 mt-2' : 'mx-2']"
          >
            <v-tooltip location="top">
              <template #activator="{ props }">
                <v-btn
                  v-if="currentDandiset !== null"
                  icon
                  size="small"
                  density="compact"
                  variant="text"
                  class="mr-1"
                  v-bind="props"
                  @click="copy('DOI')"
                >
                  <v-icon
                    size="small"
                    :color="copied === 'DOI' ? 'success' : undefined"
                  >
                    {{ copied === 'DOI' ? 'mdi-check' : 'mdi-content-copy' }}
                  </v-icon>
                </v-btn>
              </template>
              <span>{{ copied === 'DOI' ? 'Copied!' : 'Copy DOI URL to clipboard' }}</span>
            </v-tooltip>
            <span>
              DOI:
            </span>
            <v-divider
              vertical
              class="mx-2"
            />
            {{ meta.doi }}
          </v-chip>
        </v-col>
      </v-row>
      <v-row>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <v-chip
            class="text-wrap py-1 pl-1"
            style="text-align: center;"
            variant="outlined"
          >
            <v-tooltip
              location="top"
            >
              <template #activator="{ props }">
                <v-btn
                  v-if="currentDandiset !== null"
                  icon
                  size="small"
                  variant="plain"
                  v-bind="props"
                  @click="copy('dandiID')"
                >
                  <v-icon
                    size="small"
                    :color="copied === 'dandiID' ? 'success' : undefined"
                  >
                    {{ copied === 'dandiID' ? 'mdi-check' : 'mdi-content-copy' }}
                  </v-icon>
                </v-btn>
              </template>
              <span>{{ copied === 'dandiID' ? 'Copied!' : 'Copy ID to clipboard' }}</span>
            </v-tooltip>
            <span>
              ID: <span class="font-weight-bold">{{ currentDandiset.dandiset.identifier }}</span>
            </span>

            <v-divider
              vertical
              class="mx-2"
            />
            <span
              :class="`
                font-weight-bold
                ${currentDandiset.version === 'draft' ? 'orange' : 'blue'}--text text--darken-4
              `"
            >
              {{ currentDandiset.version.toUpperCase() }}
            </span>
          </v-chip>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span>
            <v-icon class="text-grey-lighten-1">mdi-account</v-icon>
            <template
              v-if="!currentDandiset.contact_person"
            >
              No contact information
            </template>
            <template v-else>
              Contact <strong>{{ currentDandiset.contact_person }}</strong>
            </template>
          </span>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span>
            <v-icon class="text-grey-lighten-1">mdi-file</v-icon>
            File Count <strong>{{ stats.asset_count }}</strong>
          </span>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span>
            <v-icon class="text-grey-lighten-1">mdi-server</v-icon>
            Size <strong>{{ transformFilesize(stats.size) }}</strong>
          </span>
        </v-col>
      </v-row>
      <v-row>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span>
            <v-icon class="text-grey-lighten-1">mdi-calendar-range</v-icon>
            Created <strong>{{ formatDate(currentDandiset.created) }}</strong>
          </span>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span>
            <v-icon class="text-grey-lighten-1">mdi-history</v-icon>
            Last update <strong>{{ formatDate(currentDandiset.modified) }}</strong>
          </span>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span v-if="meta && meta.license">
            <v-icon class="text-grey-lighten-1">mdi-gavel</v-icon>
            Licenses:
            <strong v-if="!meta.license.length">(none)</strong>
            <span
              v-for="(license, i) in meta.license"
              :key="i"
            >
              <strong>{{ license }}</strong>
              <span v-text="meta && i === meta.license.length - 1 ? '' : ', '" />
            </span>
          </span>
        </v-col>
        <v-col :cols="isXsDisplay ? 12 : 3">
          <span v-if="accessInformation && accessInformation.length">
            <v-icon class="text-grey-lighten-1">mdi-account-question</v-icon>
            Access Information:
            <span
              v-for="(item, i) in accessInformation"
              :key="i"
            >
              <strong>{{ item.status }}</strong>
              <span v-if="item.embargoedUntil">
                (embargoed until <strong>{{ formatDate(item.embargoedUntil) }}</strong>)
              </span>
              <span v-text="accessInformation && i === accessInformation.length - 1 ? '' : ', '" />
            </span>
          </span>
        </v-col>
        <v-divider class="ma-3" />
      </v-row>

      <v-row class="font-weight-light">
        <v-col>
          <!-- We use DOMPurify to sanitize against XSS -->
          <!-- eslint-disable-next-line vue/no-v-html -->
          <div v-html="htmlDescription" />

          <!-- Truncate text if necessary -->
          <a
            v-if="meta.description && (meta.description.length > MAX_DESCRIPTION_LENGTH)"
            @click="showFullDescription = !showFullDescription"
          > {{ showFullDescription ? "[ - see less ]" : "[ + see more ]" }}</a>
        </v-col>
      </v-row>

      <v-row class="justify-center">
        <v-col
          cols="12"
          class="pb-0"
        >
          <v-card
            v-if="(meta.keywords && meta.keywords.length) || (meta.license && meta.license.length)"
            variant="outlined"
            class="mb-4"
          >
            <v-card-text
              v-if="meta.keywords && meta.keywords.length"
              style="border-bottom: thin solid rgba(0, 0, 0, 0.12);"
            >
              Keywords:
              <v-chip
                v-for="(keyword, i) in meta.keywords"
                :key="i"
                size="small"
                style="margin: 5px;"
              >
                {{ keyword }}
              </v-chip>
            </v-card-text>
            <v-card-text
              v-if="subjectMatter && subjectMatter.length"
              style="border-bottom: thin solid rgba(0, 0, 0, 0.12);"
            >
              Subject matter:
              <v-chip
                v-for="(item, i) in subjectMatter"
                :key="i"
                size="small"
                style="margin: 5px;"
              >
                {{ item.name }}
              </v-chip>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>
    </v-card>

    <!-- Tab navigation -->
    <!-- The empty div marks where the tabs start, for scrolling an anchored tab into view. -->
    <div ref="tabsTop" />
    <v-tabs
      v-model="currentTab"
      bg-color="grey-lighten-5"
      class="border-b pl-9"
      show-arrows
    >
      <v-tab
        v-for="(tab, index) in tabs"
        :key="tab.name"
        :value="index"
      >
        <v-icon start>
          {{ tab.icon }}
        </v-icon>
        {{ tab.name }}
      </v-tab>
    </v-tabs>

    <!-- Dynamically render component based on current tab -->
    <v-row
      class="justify-center"
      no-gutters
    >
      <v-col cols="12">
        <component
          :is="tabs[currentTab].component"
          v-if="tabs[currentTab]"
          v-bind="{ schema, meta }"
          class="d-flex flex-column pa-9 ga-3 w-100"
        />
      </v-col>
    </v-row>
  </div>
</template>

<script setup lang="ts">
import {
  computed,
  nextTick,
  ref,
  watch,
  watchEffect,
  type ComputedRef,
} from 'vue';

import { filesize } from 'filesize';
import { marked } from 'marked';
import moment from 'moment';
import DOMPurify from 'dompurify';
import { useDisplay } from 'vuetify';

import { useDandisetStore } from '@/stores/dandiset';
import { tabAnchor, useLandingAnchor } from '@/utils/landingAnchor';
import { getDoiMetadata } from '@/utils/doi';
import { getExampleNotebooks } from '@/utils/notebooks';
import type { DandisetNotebooks } from '@/utils/notebooks';
import type { AccessInformation, DandisetStats, SubjectMatterOfTheDataset } from '@/types';

import HowToCiteTab from '@/components/DLP/HowToCiteTab.vue';
import NotebooksTab from '@/components/DLP/NotebooksTab.vue';
import OverviewTab from '@/components/DLP/OverviewTab.vue';
import ShareDialog from './ShareDialog.vue';
import StarButton from '@/components/StarButton.vue';

// max description length before it's truncated and "see more" button is shown
const MAX_DESCRIPTION_LENGTH = 400;

const baseTabs = [
  {
    name: 'Overview',
    component: OverviewTab,
    icon: 'mdi-information-outline',
  },
  {
    name: 'How to Cite',
    component: HowToCiteTab,
    icon: 'mdi-format-quote-close',
  },
];

defineProps({
  schema: {
    type: Object,
    required: true,
  },
});

const store = useDandisetStore();
const display = useDisplay();

const currentDandiset = computed(() => store.dandiset);
const isXsDisplay = computed(() => display.xs.value);
const wrapHeaderOnXs = computed(() => isXsDisplay.value && currentDandiset.value?.version !== 'draft');

const transformFilesize = (size: number) => filesize(size, { round: 1, base: 10, standard: 'si' });

const stats: ComputedRef<DandisetStats|null> = computed(() => {
  if (!currentDandiset.value) {
    return null;
  }
  const { asset_count, size } = currentDandiset.value;
  return { asset_count, size };
});

// whether or not the "see more" button has been pressed to reveal
// the full description
const showFullDescription = ref(false);
const description: ComputedRef<string> = computed(() => {
  if (!currentDandiset.value) {
    return '';
  }
  const fullDescription = currentDandiset.value.metadata?.description;
  if (!fullDescription) {
    return '';
  }
  if (fullDescription.length <= MAX_DESCRIPTION_LENGTH) {
    return fullDescription;
  }
  if (showFullDescription.value) {
    return currentDandiset.value.metadata?.description || '';
  }
  let shortenedDescription = fullDescription.substring(0, MAX_DESCRIPTION_LENGTH);
  shortenedDescription = `${shortenedDescription.substring(0, shortenedDescription.lastIndexOf(' '))}...`;
  return shortenedDescription;
});
const htmlDescription: ComputedRef<string> = computed(
  () => DOMPurify.sanitize(marked.parse(description.value) as string),
);
const meta = computed(() => currentDandiset.value?.metadata);

const accessInformation: ComputedRef<AccessInformation|undefined> = computed(
  () => meta.value?.access,
);
const subjectMatter: ComputedRef<SubjectMatterOfTheDataset|undefined> = computed(
  () => meta.value?.about,
);

const currentTab = ref(0);

const exampleNotebooks = ref<DandisetNotebooks | null>(null);

const tabs = computed(() => {
  if (!exampleNotebooks.value) {
    return baseTabs;
  }
  return [
    ...baseTabs,
    { name: 'Notebooks', component: NotebooksTab, icon: 'mdi-notebook-outline' },
  ];
});

watch(
  () => currentDandiset.value?.dandiset.identifier,
  async (identifier) => {
    currentTab.value = 0;
    const result = identifier ? await getExampleNotebooks(identifier) : null;
    if (currentDandiset.value?.dandiset.identifier === identifier) {
      exampleNotebooks.value = result;
    }
  },
  { immediate: true },
);

// The URL anchor names the open tab (#how-to-cite, #notebooks); Overview has none.
// The anchor's tab is selected once it exists: Notebooks appears only after its list
// loads. Choosing a tab updates the anchor.
const { anchor, setAnchor } = useLandingAnchor();
const isTabAnchor = (key: string) => tabs.value.some((tab) => tabAnchor(tab.name) === key);

// Like any anchor, a tab named in the URL the page opened with is scrolled into view
// (once): the tabs are usually below the fold. Clicking a tab doesn't scroll.
const tabsTop = ref<HTMLElement | null>(null);
let scrollToAnchoredTab = !!anchor.value.key;
const APP_BAR_HEIGHT = 64;

watch([() => anchor.value.key, tabs], ([key]) => {
  const index = tabs.value.findIndex((tab) => tabAnchor(tab.name) === key);
  if (index >= 0) {
    currentTab.value = index;
    if (scrollToAnchoredTab && index > 0) {
      scrollToAnchoredTab = false;
      nextTick(() => {
        const top = tabsTop.value?.getBoundingClientRect().top;
        if (top !== undefined) {
          window.scrollTo({ top: window.scrollY + top - APP_BAR_HEIGHT });
        }
      });
    }
  }
}, { immediate: true });

watch(currentTab, (index) => {
  const tab = tabs.value[index];
  if (!tab) {
    return;
  }
  if (index === 0) {
    // Only clear a tab's anchor, not one for a dialog that is open over the page.
    if (isTabAnchor(anchor.value.key)) {
      setAnchor(null);
    }
  } else if (anchor.value.key !== tabAnchor(tab.name)) {
    setAnchor(tabAnchor(tab.name));
  }
});

function formatDate(date: string): string {
  return moment(date).format('LL');
}

// The copy button ('DOI' or 'dandiID') that was just clicked. While set, that
// button shows a checkmark and a "Copied!" tooltip. It resets after 2 seconds.
const copied = ref<string | null>(null);
let copiedTimeout: ReturnType<typeof setTimeout> | undefined;

async function copy(value:string) {
  if (!meta.value) {
    throw new Error('metadata is undefined!');
  }
  const version = meta.value?.version === 'draft' ? meta.value?.identifier as string : meta.value?.id as string;
  await navigator.clipboard.writeText(value === 'dandiID' ? version : `https://doi.org/${meta.value?.doi}`);
  copied.value = value;
  clearTimeout(copiedTimeout);
  copiedTimeout = setTimeout(() => { copied.value = null; }, 2000);
}

watchEffect(async () => {
  // Inject datacite metadata into the page
  if (meta.value?.doi) {
    const metadataText = await getDoiMetadata(meta.value.doi as string);
    const script = document.createElement('script');
    script.setAttribute('type', 'application/ld+json');
    script.textContent = metadataText;
    document.head.appendChild(script);
  }
});
</script>
