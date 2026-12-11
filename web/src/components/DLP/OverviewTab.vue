<template>
  <div>
    <v-card
      v-if="contributors && contributors.length"
      prepend-icon="mdi-account-multiple"
      variant="outlined"
      height="100%"
    >
      <template #title>
        <span>Contributors</span>
      </template>
      <v-list class="d-flex flex-wrap ga-2 mx-5 mt-1 mb-4 pa-0">
        <v-chip
          v-for="(contributor, i) in contributors"
          :key="i"
          variant="outlined"
        >
          {{ contributor.name }}
          <a
            v-if="contributor.identifier && contributor.schemaKey === 'Person'"
            :href="`https://orcid.org/${contributor.identifier}`"
            target="_blank"
            class="mx-1 d-flex align-center"
          >
            <img
              alt="ORCID logo"
              src="https://info.orcid.org/wp-content/uploads/2019/11/orcid_16x16.png"
              width="16"
              height="16"
            >
          </a>
          <a
            v-if="contactPeople.has(contributor.name)"
            :href="contributor.email ? `mailto:${contributor.email}` : undefined"
            class="mx-1 text-decoration-none"
          >
            <v-icon color="info">mdi-card-account-mail</v-icon>
          </a>
        </v-chip>
      </v-list>
    </v-card>
    <MetadataCard
      :items="fundingInformation"
      name="Funding information"
      icon="mdi-currency-usd"
    >
      <template #content="slotProps">
        <div
          class="text-caption text-grey-darken-1"
        >
          <span v-if="slotProps.item.awardNumber">
            <strong>Award Number: </strong>{{ slotProps.item.awardNumber }}
          </span>
        </div>
      </template>
      <template #emptyFallback>
        <v-banner
          density="comfortable"
          class="mb-0 bg-blue-grey-lighten-5"
          icon="mdi-information-outline"
        >
          <v-banner-text>
            <div class="font-weight-bold">
              No funding information provided.
            </div>
          </v-banner-text>
          <template
            v-if="!readonly"
            #actions
          >
            <v-btn
              variant="outlined"
              @click="openMeditorForNewFundingSource"
            >
              <v-icon>mdi-plus</v-icon>
              Add funding information
            </v-btn>
          </template>
        </v-banner>
      </template>
    </MetadataCard>

    <AnatomyCard :about="meta.about" />

    <MetadataCard
      v-if="protocols && protocols.length"
      :items="protocols"
      name="Protocols"
      icon="mdi-file-document-check"
    >
      <template #content="slotProps">
        <div class="text-caption text-grey-darken-1">
          <a
            :href="slotProps.item"
            target="_blank"
            rel="noopener"
          >
            {{ slotProps.item }}
          </a>
        </div>
      </template>
    </MetadataCard>

    <MetadataCard
      v-if="relatedResources && relatedResources.length"
      :items="relatedResources"
      name="Related resources"
      icon="mdi-book"
    >
      <template #content="slotProps">
        <span
          v-if="slotProps.item.identifier"
          class="text-caption text-grey-darken-1 related-resource"
        >
          <strong>ID: </strong>{{ slotProps.item.identifier }}
          <br>
        </span>
        <span
          v-if="slotProps.item.resourceType"
          class="text-caption text-grey-darken-1"
        >
          <strong>Resource Type: </strong>{{ slotProps.item.resourceType }}
          <br>
        </span>
        <span
          v-if="slotProps.item.repository"
          class="text-caption text-grey-darken-1"
        >
          <strong>Repo: </strong>{{ slotProps.item.repository }}
          <br>
        </span>
        <span
          v-if="slotProps.item.relation"
          class="text-caption text-grey-darken-1"
        >
          <strong>Relation: </strong>{{ slotProps.item.relation }}
        </span>
      </template>
      <template #links="slotProps">
        <v-btn
          v-if="slotProps.item.url"
          icon
          variant="text"
          :href="slotProps.item.url"
          target="_blank"
          rel="noopener"
        >
          <v-icon>mdi-link</v-icon>
        </v-btn>
      </template>
    </MetadataCard>

    <v-card
      v-if="assetSummary"
      prepend-icon="mdi-clipboard-list"
      variant="outlined"
    >
      <template #title>
        <v-progress-circular
          v-if="assetSummaryBeingComputed"
          class="mr-3"
          size="20"
          indeterminate
        />
        Assets Summary
      </template>
      <v-list
        :style="`column-count: ${assetSummaryColumnCount};`"
        class="mx-5 mt-1 mb-4 pa-0"
      >
        <div
          v-if="assetSummaryBeingComputed"
          class="text-subtitle-2"
        >
          The assets summary is being computed, please wait.
        </div>
        <div
          v-else-if="!assetSummary || !Object.keys(assetSummary).length"
          class="font-italic font-weight-bold"
          v-text="`This Dandiset does not contain any valid assets.${currentDandiset?.asset_validation_errors.length ? ' Please check the asset validation errors on the right panel.' : ''}`"
        />
        <div
          v-for="([type, items], i) in Object.entries(assetSummary)"
          v-else
          :key="i"
        >
          <div
            v-if="items && items.length"
            class="d-inline-block"
            style="width: 100%;"
          >
            <span class="font-weight-bold">
              {{ type }}
            </span>
            <div
              v-for="(item, ii) in items"
              :key="ii"
              :title="type"
              background-color="grey lighten-4"
              class="bg-grey-lighten-4"
              style="width: 100%;"
            >
              <div
                class="pl-2 my-1 py-1"
                :style="`border-left: medium solid ${theme.current.value.colors.primary};
                            line-height: 1.25`"
              >
                <v-row
                  no-gutters
                  class="align-center py-0"
                  style="min-height: 2em;"
                >
                  <v-col style="min-width: 0;">
                    <span>{{ item.name || item.identifier || item.id || item }}</span>
                  </v-col>
                  <v-col cols="auto">
                    <v-btn
                      v-if="isURL(item.identifier)"
                      icon
                      variant="text"
                      :href="item.identifier"
                      target="_blank"
                      rel="noopener"
                    >
                      <v-icon>mdi-link</v-icon>
                    </v-btn>
                  </v-col>
                </v-row>
                <span
                  v-if="!isURL(item.identifier)"
                  class="text-caption text-grey-darken-1"
                >
                  {{ item.identifier }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </v-list>
    </v-card>

    <MetadataCard
      v-if="associatedProjects && associatedProjects.length"
      :items="associatedProjects"
      name="Associated Projects"
      icon="mdi-file-document-multiple"
    >
      <template #content="slotProps">
        <span
          v-if="slotProps.item.identifier"
          class="text-caption text-grey-darken-1 related-resource"
        >
          <strong>Identifier: </strong>{{ slotProps.item.identifier }}
          <br>
        </span>
      </template>
    </MetadataCard>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue';
import { useDisplay, useTheme } from 'vuetify';

import MetadataCard from '@/components/DLP/MetadataCard.vue';
import AnatomyCard from '@/components/DLP/AnatomyCard.vue';
import { useDandisetStore } from '@/stores/dandiset';
import { open, queueNewItem, setTab } from '@/components/Meditor/state';

import type { ComputedRef, PropType } from 'vue';
import type { AssociatedProjects, DandisetMetadata, RelatedResource, Protocol } from '@/types';

// Asset summary fields to hide
const ASSET_SUMMARY_BLACKLIST = new Set([
  'numberOfBytes',
  'numberOfFiles',
  'schemaKey',
]);

/**
 * Determines if the given string is a URL
 */
function isURL(str: string): boolean {
  let url;
  try {
    url = new URL(str);
  } catch {
    return false;
  }

  return url.protocol === 'http:' || url.protocol === 'https:';
}

const props = defineProps({
  schema: {
    type: Object,
    required: true,
  },
  meta: {
    type: Object as PropType<DandisetMetadata>,
    required: true,
  },
});

const theme = useTheme();
const display = useDisplay();

const store = useDandisetStore();
const currentDandiset = computed(() => store.dandiset);
const readonly = computed(() => !store.userCanModifyDandiset);

const contributors = computed(
  () => props.meta.contributor?.filter(
    (contributor) => !!(contributor.includeInCitation),
  ),
);
const fundingInformation = computed(
  () => props.meta.contributor?.filter(
    (contributor) => !!(contributor.schemaKey === 'Organization')
        // Only include organizations with "Sponsor" or "Funder" roles in Funding Information
        && (contributor.roleName?.includes('dcite:Funder') || contributor.roleName?.includes('dcite:Sponsor')),
  ) || [],
);

const relatedResources: ComputedRef<RelatedResource|undefined> = computed(
  () => props.meta.relatedResource,
);

const protocols: ComputedRef<Protocol|undefined> = computed(
  () => props.meta.protocol,
);

const associatedProjects: ComputedRef<AssociatedProjects|undefined> = computed(
  () => props.meta.wasGeneratedBy,
);

// Label for an assetsSummary field: its title in the schema (e.g. "Number of Subjects"),
// or, if the schema has none, the field name split at capitals ("dataStandard" -> "Data Standard").
function assetSummaryLabel(key: string): string {
  const title = props.schema.$defs?.AssetsSummary?.properties?.[key]?.title;
  if (typeof title === 'string' && title) {
    return title;
  }
  const spaced = key.replace(/[A-Z]/g, (letter) => ` ${letter.toUpperCase()}`);
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

const assetSummary = computed<Record<string, any>>(
  () => Object.fromEntries(Object.entries(props.meta.assetsSummary).filter(
    // filter out assetSummary fields we don't want to display
    ([key, value]) => !!value && !ASSET_SUMMARY_BLACKLIST.has(key),
  ).map(
    ([key, value]) => [assetSummaryLabel(key), value],
  )
  // convert primitive types to single-element arrays so they can be more easily rendered
    .map(([key, value]: any) => (typeof value === 'object' ? [key, value] : [key, [value]]))),
);

// Approximate a good column count for asset summary card
const assetSummaryColumnCount = computed(
  () => (display.mdAndDown.value ? 1
    : Math.min(Object.keys(assetSummary.value).length, 3)),
);

const assetSummaryBeingComputed = computed<boolean>(() => currentDandiset.value?.status === 'Pending');

const contactPeople = computed(
  () => new Set(contributors.value
    .filter((contributor) => contributor.roleName?.includes('dcite:ContactPerson'))
    .map((contributor) => contributor.name)),
);

function openMeditorForNewFundingSource() {
  queueNewItem('contributor', { schemaKey: 'Organization', roleName: ['dcite:Funder'] });
  setTab('contributor');
  open.value = true;
}

let timer: number | undefined;
onMounted(() => {
  timer = window.setInterval(async () => {
    if (!currentDandiset.value || !assetSummaryBeingComputed.value) {
      return;
    }
    const { identifier } = currentDandiset.value.dandiset;
    const { version } = currentDandiset.value;
    await store.fetchDandiset({ identifier, version });
  }, 5000);
});
onUnmounted(() => {
  if (timer === undefined) {
    throw Error('Invalid timer value');
  }
  window.clearInterval(timer);
});

</script>
