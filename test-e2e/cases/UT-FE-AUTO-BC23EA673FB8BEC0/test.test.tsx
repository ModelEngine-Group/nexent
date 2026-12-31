// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { TFunction } from 'i18next';

import { getTagSearchPredicates } from '@/lib/systemTagLabels';
import GroupedTagFilter from '@/components/tag/GroupedTagFilter';
import type { TagDefinition, TagValue } from '@/types/tagManagement';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      opts && typeof opts === 'object' && 'defaultValue' in opts ? String(opts.defaultValue) : key,
  }),
}));

if (typeof window !== 'undefined') {
  if (!window.matchMedia) {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }),
    });
  }
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
}

const t = ((key: string) => key) as TFunction;

function tagValue(overrides: Partial<TagValue> = {}): TagValue {
  return {
    value_id: 1,
    display_value: 'Alpha',
    normalized_value: 'alpha',
    sort_order: 0,
    status: 'active',
    ...overrides,
  };
}

function tagDefinition(overrides: Partial<TagDefinition> = {}): TagDefinition {
  return {
    definition_id: 1,
    bucket_id: 100,
    definition_key: 'category',
    definition_name: 'Category',
    selection_mode: 'single_select',
    sort_order: 0,
    status: 'active',
    active_value_count: 0,
    value_capacity: 100,
    values: [],
    ...overrides,
  };
}

describe('getTagSearchPredicates', () => {
  it('UT-FE-AUTO-BC23EA673FB8BEC0 returns no predicates for an empty or whitespace search', () => {
    const defs = [tagDefinition({ values: [tagValue({ value_id: 1 })] })];
    expect(getTagSearchPredicates(defs, '', t)).toEqual([]);
    expect(getTagSearchPredicates(defs, '   ', t)).toEqual([]);
  });

  it('returns no predicates when definitions are missing', () => {
    expect(getTagSearchPredicates(null, 'alpha', t)).toEqual([]);
    expect(getTagSearchPredicates(undefined, 'alpha', t)).toEqual([]);
  });

  it('matches every active value when the definition name matches', () => {
    const defs = [
      tagDefinition({
        definition_id: 10,
        definition_name: 'Deployment',
        values: [
          tagValue({ value_id: 1, display_value: 'Cloud', normalized_value: 'cloud' }),
          tagValue({ value_id: 2, display_value: 'Local', normalized_value: 'local' }),
          tagValue({ value_id: 3, display_value: 'Disabled', normalized_value: 'disabled', status: 'disabled' }),
        ],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'deploy', t)).toEqual([
      { definition_id: 10, value_ids: [1, 2] },
    ]);
  });

  it('matches the definition key', () => {
    const defs = [
      tagDefinition({
        definition_id: 11,
        definition_key: 'runtime-kind',
        definition_name: 'Runtime Kind',
        values: [tagValue({ value_id: 5, display_value: 'Node', normalized_value: 'node' })],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'runtime-k', t)).toEqual([
      { definition_id: 11, value_ids: [5] },
    ]);
  });

  it('narrows to a single value when only that value matches', () => {
    const defs = [
      tagDefinition({
        definition_id: 12,
        values: [
          tagValue({ value_id: 1, display_value: 'Alpha', normalized_value: 'alpha' }),
          tagValue({ value_id: 2, display_value: 'Beta', normalized_value: 'beta' }),
        ],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'beta', t)).toEqual([
      { definition_id: 12, value_ids: [2] },
    ]);
  });

  it('matches the normalized value text', () => {
    const defs = [
      tagDefinition({
        definition_id: 13,
        values: [tagValue({ value_id: 7, display_value: 'Alpha', normalized_value: 'alpha_ml' })],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'alpha_ml', t)).toEqual([
      { definition_id: 13, value_ids: [7] },
    ]);
  });

  it('returns an empty array when nothing matches', () => {
    const defs = [
      tagDefinition({
        definition_id: 14,
        values: [tagValue({ value_id: 1, display_value: 'Alpha', normalized_value: 'alpha' })],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'zzz-no-match', t)).toEqual([]);
  });

  it('emits one predicate per matching definition', () => {
    const defs = [
      tagDefinition({
        definition_id: 1,
        values: [tagValue({ value_id: 11, display_value: 'Alpha', normalized_value: 'alpha' })],
      }),
      tagDefinition({
        definition_id: 2,
        definition_name: 'Scope',
        values: [
          tagValue({ value_id: 21, display_value: 'Public', normalized_value: 'public' }),
          tagValue({ value_id: 22, display_value: 'Private', normalized_value: 'private' }),
        ],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'alpha', t)).toEqual([
      { definition_id: 1, value_ids: [11] },
    ]);
    expect(getTagSearchPredicates(defs, 'scope', t)).toEqual([
      { definition_id: 2, value_ids: [21, 22] },
    ]);
  });

  it('omits definitions whose matching value set is empty', () => {
    const defs = [
      tagDefinition({
        definition_id: 1,
        values: [tagValue({ value_id: 1, display_value: 'Alpha', normalized_value: 'alpha' })],
      }),
      tagDefinition({
        definition_id: 2,
        values: [tagValue({ value_id: 2, display_value: 'Beta', normalized_value: 'beta' })],
      }),
    ];
    expect(getTagSearchPredicates(defs, 'alpha', t)).toEqual([
      { definition_id: 1, value_ids: [1] },
    ]);
  });
});

describe('GroupedTagFilter', () => {
  it('selects structured values and clears them', async () => {
    const onChange = vi.fn();
    const renderFilter = (value: { definition_id: number; value_ids: number[] }[]) => (
      <GroupedTagFilter title="Tags" label="Filter" definitions={[tagDefinition({values: [tagValue()]})]} value={value} onChange={onChange} />
    );
    const view = render(renderFilter([]));
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Alpha' }));
    const selected = [{ definition_id: 1, value_ids: [1] }];
    expect(onChange).toHaveBeenLastCalledWith(selected);
    view.rerender(renderFilter(selected));
    fireEvent.click(screen.getByRole('button', { name: 'tagManagement.groupedFilter.clearAll' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
});
