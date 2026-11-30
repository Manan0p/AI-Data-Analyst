import React from 'react';

export function DashboardSkeleton() {
  return (
    <div className="max-w-[1400px] mx-auto px-gutter-canvas py-space-lg space-y-space-lg animate-pulse">
      <div className="h-28 rounded-2xl bg-surface-container-low border border-outline-variant/20" />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-space-md">
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-36 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        ))}
      </div>
      <div className="h-64 rounded-xl bg-surface-container-low border border-outline-variant/20" />
    </div>
  );
}

export function DatasetsSkeleton() {
  return (
    <div className="max-w-[1400px] mx-auto px-gutter-canvas py-space-lg space-y-space-lg animate-pulse">
      <div className="space-y-2">
        <div className="h-4 w-20 rounded bg-surface-container-high" />
        <div className="h-9 w-48 rounded bg-surface-container-high" />
        <div className="h-4 w-72 rounded bg-surface-container-low" />
      </div>
      <div className="h-40 rounded-2xl bg-surface-container-low border border-outline-variant/20" />
      <div className="space-y-3">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="h-14 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        ))}
      </div>
    </div>
  );
}

export function InsightsSkeleton() {
  return (
    <div className="w-full px-gutter-canvas py-space-lg flex flex-col gap-space-lg max-w-[1600px] mx-auto animate-pulse">
      <div className="h-12 rounded-xl bg-surface-container-low border border-outline-variant/20" />
      <div className="h-44 rounded-xl bg-surface-container-low border border-outline-variant/20" />
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-space-md">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="h-32 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        ))}
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-space-lg">
        <div className="lg:col-span-2 h-96 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        <div className="h-96 rounded-xl bg-surface-container-low border border-outline-variant/20" />
      </div>
    </div>
  );
}

export function AnalyseSkeleton() {
  return (
    <div className="flex h-[calc(100vh-64px)] flex-col bg-surface overflow-hidden animate-pulse">
      <div className="h-14 border-b border-outline-variant/20 bg-surface-container-lowest px-gutter-canvas flex items-center justify-between">
        <div className="h-5 w-64 rounded bg-surface-container-high" />
        <div className="flex gap-2">
          <div className="h-8 w-28 rounded-lg bg-surface-container-low" />
          <div className="h-8 w-24 rounded-lg bg-surface-container-low" />
        </div>
      </div>
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-2 overflow-hidden">
        <div className="border-r border-outline-variant/20 p-space-md flex flex-col justify-between">
          <div className="space-y-4">
            <div className="h-12 w-3/4 ml-auto rounded-2xl bg-primary-fixed/40" />
            <div className="h-36 w-full rounded-xl bg-surface-container-low" />
            <div className="h-24 w-5/6 rounded-xl bg-surface-container-low" />
          </div>
          <div className="h-24 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        </div>
        <div className="hidden lg:flex flex-col p-space-md gap-4">
          <div className="h-9 w-72 rounded-lg bg-surface-container-low" />
          <div className="flex-1 rounded-xl bg-surface-container-low border border-outline-variant/20" />
        </div>
      </div>
    </div>
  );
}

export function ExploreSkeleton() {
  return (
    <div className="flex h-[calc(100vh-64px)] flex-col bg-surface animate-pulse">
      <div className="h-14 border-b border-outline-variant/20 bg-surface-container-lowest px-gutter-canvas flex items-center justify-between">
        <div className="h-5 w-64 rounded bg-surface-container-high" />
        <div className="flex gap-2">
          <div className="h-8 w-24 rounded-lg bg-surface-container-low" />
          <div className="h-8 w-32 rounded-lg bg-surface-container-low" />
        </div>
      </div>
      <div className="h-12 border-b border-outline-variant/20 bg-surface-container-low/60 px-gutter-canvas flex items-center gap-3">
        {[1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="h-7 w-32 rounded-lg bg-surface-container-high/70" />
        ))}
      </div>
      <div className="p-gutter-canvas space-y-2.5 flex-1">
        {[1, 2, 3, 4, 5, 6, 7, 8].map((i) => (
          <div key={i} className="h-10 rounded-lg bg-surface-container-low" />
        ))}
      </div>
    </div>
  );
}
