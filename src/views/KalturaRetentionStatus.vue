<template>
  <div v-if="!contextStore.isLoading" class="mx-10 my-5">
    <Header1 class="mb-4" text="View Kaltura Media Retention Status" />
    <p class="my-4">
      The
      <OutboundLink
        id="kaltura-retention-policy-link"
        href="https://rtl.berkeley.edu/services-programs/kaltura/kaltura-service-policies"
        text="Kaltura retention policy"
      />
      applies to all UC Berkeley users of Kaltura: All Kaltura media that has not been played in 4 years is subject to deletion. (Media will first be moved to Recycle Bin, where it will remain for 90 days before being fully deleted.)
    </p>
    <p class="my-4">
      <strong>
        The chart below lists your Kaltura entries that are scheduled to soon be acted on according to the policy. You are either an Owner or a Co-editor of these entries. Listed entries are scheduled to be moved to the Recycle Bin in the next 6 months (assuming they are not played in that time) or are already in the Owner's Recycle Bin.
      </strong>
      If you need to preserve any of the items listed below, you can either
      <OutboundLink
        id="kaltura-exempt-link"
        href="https://berkeley.service-now.com/kb/en?id=kb_article_view&sysparm_article=KB0015711"
        text="exempt"
      />
      them individually (if Status is “To be moved to Recycle Bin”), or, if you are the Owner,
      <OutboundLink
        id="kaltura-restore-link"
        href="https://berkeley.service-now.com/kb/en?id=kb_article_view&sysparm_article=KB0015722"
        text="restore"
      />
      items (if status is “In Recycle Bin”) and then exempt those items.
    </p>
    <p class="my-4">
      The list is updated on a daily basis and may inaccurately list media exempted or played in the previous 24 hours.
      (Note also that if the 'Take action by' date is in the past, the media is in the process of being moved to the Recycle Bin.
      For more info, see KB article "<OutboundLink
        id="kaltura-retention-faq-link"
        class="faq-link"
        href="https://berkeley.service-now.com/kb/en?id=kb_article_view&sysparm_article=KB0015803"
        text="Frequently Asked Questions about the Kaltura Media Retention Dashboard"
      />".)
    </p>
    <div aria-live="polite">
      <v-alert
        v-if="error"
        id="kaltura-retention-status-error"
        class="my-3"
        density="compact"
        role="none"
        :text="error"
        type="warning"
      />
    </div>
    <p v-if="!error && !items.length" id="kaltura-retention-status-no-entries" class="my-4">
      You have no Kaltura recordings in the Recycle Bin or scheduled to be moved to it.
    </p>
    <table
      v-if="items.length"
      id="kaltura-retention-status-table"
      :aria-busy="isReloading"
      class="border-0 border-b-md border-t-md w-100"
      :class="{'opacity-50': isReloading}"
    >
      <caption class="sr-only">Kaltura recordings in the Recycle Bin or scheduled to be moved to it, and the dates by which to take action</caption>
      <thead class="bg-surface-light">
        <tr>
          <th class="font-weight-bold px-3 py-2 text-left" scope="col">Entry Name</th>
          <th class="font-weight-bold px-3 py-2 text-left" scope="col">Entry ID</th>
          <th
            :aria-sort="getAriaSort('status')"
            class="font-weight-bold px-3 py-2 text-left"
            scope="col"
          >
            <button
              id="kaltura-retention-status-sort-status"
              class="sort-button"
              type="button"
              @click="sortBy('status')"
            >
              Status
              <v-icon :icon="getSortIcon('status')" size="small" />
            </button>
          </th>
          <th class="font-weight-bold px-3 py-2 text-left" scope="col">Role</th>
          <th class="font-weight-bold px-3 py-2 text-left" scope="col">Course Sites or MediaSpace Channels Where Published</th>
          <th
            :aria-sort="getAriaSort('takeActionBy')"
            class="font-weight-bold px-3 py-2 text-left"
            scope="col"
          >
            <button
              id="kaltura-retention-status-sort-take-action-by"
              class="sort-button"
              type="button"
              @click="sortBy('takeActionBy')"
            >
              Take Action By
              <v-icon :icon="getSortIcon('takeActionBy')" size="small" />
            </button>
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="item in items"
          :id="`kaltura-retention-status-row-${item.entryId}`"
          :key="item.entryId"
          class="border-0 border-t-sm"
        >
          <td :id="`kaltura-retention-status-name-${item.entryId}`" class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Entry Name:</span>{{ item.entryName }}
          </td>
          <td class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Entry ID:</span>{{ item.entryId }}
          </td>
          <td :id="`kaltura-retention-status-status-${item.entryId}`" class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Status:</span>{{ statusLabels[item.status] }}
          </td>
          <td :id="`kaltura-retention-status-role-${item.entryId}`" class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Role:</span>{{ item.roles.join(', ') }}
          </td>
          <td :id="`kaltura-retention-status-published-${item.entryId}`" class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Course Sites or MediaSpace Channels Where Published:</span>
            <div>
              <span v-if="!item.publications.length">None</span>
              <ul v-if="item.publications.length" class="list-unstyled">
                <li v-for="publication in getVisiblePublications(item)" :key="getPublicationKey(publication)">
                  <OutboundLink :id="`kaltura-retention-status-${item.entryId}-${getPublicationKey(publication)}`" :href="publication.url">
                    {{ publication.name }}
                  </OutboundLink>
                </li>
              </ul>
              <button
                v-if="item.publications.length > MAX_PUBLICATIONS_SHOWN"
                :id="`kaltura-retention-status-more-${item.entryId}`"
                :aria-expanded="expandedEntryIds.has(item.entryId)"
                class="link-button"
                type="button"
                @click="toggleExpanded(item.entryId)"
              >
                {{ expandedEntryIds.has(item.entryId) ? 'Show fewer' : `${item.publications.length - MAX_PUBLICATIONS_SHOWN} more` }}
              </button>
            </div>
          </td>
          <td :id="`kaltura-retention-status-take-action-by-${item.entryId}`" class="align-middle px-3 py-2">
            <span aria-hidden="true" class="row-label">Take Action By:</span>{{ getTakeActionBy(item) }}
          </td>
        </tr>
      </tbody>
    </table>
    <div v-if="total > PAGE_SIZE" class="align-center d-flex flex-wrap ga-4 mt-3">
      <p id="kaltura-retention-status-count" class="mb-0" tabindex="-1">Showing {{ items.length }} of {{ total }} recordings</p>
      <button
        v-if="items.length < total"
        id="kaltura-retention-status-load-more"
        class="link-button"
        :disabled="isLoadingMore || isReloading"
        type="button"
        @click="loadMore"
      >
        {{ isLoadingMore ? 'Loading...' : `Show next ${Math.min(PAGE_SIZE, total - items.length)}` }}
      </button>
    </div>
  </div>
</template>

<script lang="ts" setup>
import {mdiArrowDown, mdiArrowUp, mdiSwapVertical} from '@mdi/js'
import {onMounted, ref} from 'vue'
import Header1 from '@/components/utils/Header1.vue'
import moment from 'moment-timezone'
import OutboundLink from '@/components/utils/OutboundLink.vue'
import {alertScreenReader, putFocusNextTick} from '@/utils'
import {getKalturaRetentionStatus} from '@/api/kaltura'
import type {KalturaPublication, KalturaRetentionStatusItem, KalturaRetentionStatusPage} from '@/lib/types'
import {useContextStore} from '@/stores/context'

type SortKey = 'status' | 'takeActionBy'

const MAX_PUBLICATIONS_SHOWN = 2
const PAGE_SIZE = 50

const sortLabels: Record<SortKey, string> = {
  status: 'Status',
  takeActionBy: 'Take Action By'
}
const statusLabels: Record<string, string> = {
  inRecycleBin: 'In Recycle Bin',
  toBeRecycled: 'To be moved to Recycle Bin'
}

const contextStore = useContextStore()
const error = ref()
const expandedEntryIds = ref(new Set<string>())
const isLoadingMore = ref(false)
const isReloading = ref(false)
const isSortDescending = ref(false)
const items = ref<KalturaRetentionStatusItem[]>([])
const sortKey = ref<SortKey>('takeActionBy')
const total = ref(0)

// The server sorts the whole list and returns it a page at a time. Changing the sort starts over, and a response to a request made
// before the sort changed must not be used, hence the generation.
let generation = 0
// The next page is fetched as soon as the current one arrives, so that it is usually ready by the time it is asked for.
let nextPage: Promise<KalturaRetentionStatusPage> | undefined

onMounted(() => {
  loadFirstPage().finally(() => contextStore.loadingComplete())
})

const fetchPage = (offset: number) => {
  return getKalturaRetentionStatus(offset, PAGE_SIZE, sortKey.value, isSortDescending.value ? 'desc' : 'asc')
}

const getAriaSort = (key: SortKey) => {
  return sortKey.value === key ? (isSortDescending.value ? 'descending' : 'ascending') : 'none'
}

const getPublicationKey = (publication: KalturaPublication) => {
  return `${publication.type}-${publication.canvasSiteId || publication.channelId}`
}

const getSortIcon = (key: SortKey) => {
  return sortKey.value === key ? (isSortDescending.value ? mdiArrowDown : mdiArrowUp) : mdiSwapVertical
}

const getTakeActionBy = (item: KalturaRetentionStatusItem) => {
  return item.takeActionBy ? moment(item.takeActionBy, 'YYYY-MM-DD').format('MMM D, YYYY') : 'N/A'
}

const getVisiblePublications = (item: KalturaRetentionStatusItem) => {
  return expandedEntryIds.value.has(item.entryId) ? item.publications : item.publications.slice(0, MAX_PUBLICATIONS_SHOWN)
}

const loadFirstPage = () => {
  const requestGeneration = ++generation
  nextPage = undefined
  error.value = undefined
  return fetchPage(0).then(
    page => {
      if (requestGeneration === generation) {
        items.value = page.items
        total.value = page.total
        prefetchNextPage()
      }
    },
    e => {
      if (requestGeneration === generation) {
        error.value = e
      }
    }
  )
}

const loadMore = () => {
  if (isLoadingMore.value) {
    return
  }
  isLoadingMore.value = true
  error.value = undefined
  const requestGeneration = generation
  const request = nextPage || fetchPage(items.value.length)
  nextPage = undefined
  request.then(
    page => {
      if (requestGeneration === generation) {
        // Should the list have changed since the last page, do not show a recording twice.
        const shown = new Set(items.value.map(item => item.entryId))
        items.value.push(...page.items.filter(item => !shown.has(item.entryId)))
        total.value = page.total
        alertScreenReader(`Loaded ${page.items.length} more recordings. Showing ${items.value.length} of ${total.value}.`)
        prefetchNextPage()
        if (items.value.length >= total.value) {
          // The button is gone, so keep keyboard and screen reader users from losing their place.
          putFocusNextTick('kaltura-retention-status-count')
        }
      }
    },
    e => {
      if (requestGeneration === generation) {
        error.value = e
      }
    }
  ).finally(() => isLoadingMore.value = false)
}

const prefetchNextPage = () => {
  nextPage = undefined
  if (items.value.length < total.value) {
    nextPage = fetchPage(items.value.length)
    // A failure is reported if and when the page is wanted.
    nextPage.catch(() => undefined)
  }
}

const sortBy = (key: SortKey) => {
  isSortDescending.value = sortKey.value === key ? !isSortDescending.value : false
  sortKey.value = key
  isReloading.value = true
  alertScreenReader(`Sorting by ${sortLabels[key]}, ${isSortDescending.value ? 'descending' : 'ascending'}.`)
  loadFirstPage().finally(() => isReloading.value = false)
}

const toggleExpanded = (entryId: string) => {
  if (!expandedEntryIds.value.delete(entryId)) {
    expandedEntryIds.value.add(entryId)
  }
}
</script>

<style scoped lang="scss">
.align-middle {
  vertical-align: middle;
}
// A link in the middle of a sentence is inline, so that the quotation marks around it stay with its first and last words when it wraps.
.faq-link {
  display: inline !important;
}
.link-button {
  color: rgb(var(--v-theme-primary));
  text-decoration: underline;
}
.row-label {
  display: none;
}
.sort-button {
  align-items: center;
  display: inline-flex;
  font-weight: inherit;
  gap: 4px;
  text-align: left;
}
@media screen and (max-width: 960px) {
  #kaltura-retention-status-table {
    thead {
      border: 0;
      clip: rect(0 0 0 0);
      height: 1px;
      margin: -1px;
      overflow: hidden;
      padding: 0;
      position: absolute;
      width: 1px;
    }
    tbody tr {
      border: 0;
      border-bottom: 1pt solid rgba(var(--v-border-color), var(--v-border-opacity));
      display: block;
      padding-bottom: 8px;
      width: 100%;
    }
    tbody td {
      align-items: center;
      border: 0;
      display: flex;
      padding: 4px 12px;
      width: 100%;
    }
  }
  .row-label {
    display: inline-block;
    flex-shrink: 0;
    font-weight: bold;
    width: 40%;
  }
}
</style>
