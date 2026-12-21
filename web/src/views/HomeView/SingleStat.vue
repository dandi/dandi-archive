<template>
  <div class="text-center">
    <div
      class="text-h4 font-weight-light text-light-blue-darken-2"
      data-id="value"
    >
      {{ value }}
    </div>
    <div
      class="text-body-2 text-medium-emphasis d-flex align-center justify-center ga-1"
      data-id="name"
    >
      <a
        v-if="href"
        :href="href"
        class="text-light-blue-darken-3 text-decoration-none"
      >{{ name }}</a>
      <span v-else>{{ name }}</span>
      <v-tooltip
        v-if="description"
        location="right"
      >
        <template #activator="{ props }">
          <v-icon
            size="x-small"
            v-bind="props"
          >
            mdi-help-circle-outline
          </v-icon>
        </template>
        {{ description }}
      </v-tooltip>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

export default defineComponent({
  name: 'SingleStat',
  props: {
    value: { type: String, required: true },
    name: { type: String, required: true },
    description: { type: String, default: null, required: false },
    href: { type: String, default: null, required: false },
  },
});
</script>
