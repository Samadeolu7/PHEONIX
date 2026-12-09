/**
 * Public holidays for the organisation.
 *
 * Every night, each working day (Mon-Fri) with no clock-in is recorded as
 * "absent", or "on leave" under approved leave. Days listed here are skipped,
 * so nobody is marked absent on a public holiday. Holidays apply to all
 * branches. Adding one after the night has passed doesn't undo absences
 * already marked for that day; edit those records instead.
 */
import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarOff, Loader2, Plus, Trash2 } from 'lucide-react';
import { clockService } from '../../services/clockService';

const fmt = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });

const PublicHolidaysPanel: React.FC = () => {
  const queryClient = useQueryClient();
  const year = new Date().getFullYear();
  const [date, setDate] = useState('');
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);

  const holidays = useQuery({
    queryKey: ['public-holidays'],
    queryFn: () => clockService.getPublicHolidays(),
  });

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['public-holidays'] });

  const add = useMutation({
    mutationFn: () => clockService.addPublicHoliday({ date, name: name.trim() }),
    onSuccess: () => {
      setDate('');
      setName('');
      setError(null);
      refresh();
    },
    onError: (e: unknown) => {
      const data = (e as { response?: { data?: { error?: string } }; message?: string }) ?? {};
      setError(data.response?.data?.error ?? data.message ?? 'Could not add the holiday.');
    },
  });

  const remove = useMutation({
    mutationFn: (id: number) => clockService.deletePublicHoliday(id),
    onSuccess: refresh,
  });

  return (
    <div className="mt-6 rounded-lg bg-white p-4 shadow">
      <div className="mb-1 flex items-center gap-2">
        <CalendarOff className="h-5 w-5 text-indigo-600" />
        <h2 className="text-lg font-semibold text-gray-900">Public holidays</h2>
      </div>
      <p className="mb-4 text-sm text-gray-600">
        Each night, a working day (Mon–Fri) with no clock-in is recorded as <strong>absent</strong>{' '}
        (or <strong>on leave</strong> under approved leave). Nobody is marked absent on the days
        below. Add a holiday before the day; one added afterwards doesn&apos;t undo absences already
        marked. Edit those records instead.
      </p>

      <form
        className="mb-4 flex flex-wrap items-end gap-2"
        onSubmit={event => {
          event.preventDefault();
          if (date && name.trim()) add.mutate();
        }}
      >
        <label className="text-sm text-gray-700">
          <span className="mb-1 block text-xs text-gray-500">Date</span>
          <input
            type="date"
            value={date}
            min={`${year}-01-01`}
            onChange={event => setDate(event.target.value)}
            className="rounded-lg border border-gray-300 px-3 py-2 text-sm"
            required
          />
        </label>
        <label className="min-w-[12rem] flex-1 text-sm text-gray-700">
          <span className="mb-1 block text-xs text-gray-500">Name</span>
          <input
            type="text"
            value={name}
            maxLength={120}
            placeholder="e.g. Christmas Day"
            onChange={event => setName(event.target.value)}
            className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm"
            required
          />
        </label>
        <button
          type="submit"
          disabled={add.isPending || !date || !name.trim()}
          className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {add.isPending ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Plus className="h-4 w-4" />
          )}
          Add holiday
        </button>
      </form>
      {error && <p className="mb-3 text-sm text-red-700">{error}</p>}

      {holidays.isLoading ? (
        <Loader2 className="h-5 w-5 animate-spin text-gray-400" />
      ) : holidays.isError ? (
        <p className="text-sm text-red-700">Couldn&apos;t load public holidays.</p>
      ) : (holidays.data ?? []).length === 0 ? (
        <p className="text-sm text-gray-500">No public holidays added for {year} onwards.</p>
      ) : (
        <ul className="divide-y divide-gray-100">
          {(holidays.data ?? []).map(holiday => (
            <li key={holiday.id} className="flex items-center justify-between py-2 text-sm">
              <span>
                <span className="font-medium text-gray-900">{fmt(holiday.date)}</span>
                <span className="ml-2 text-gray-600">{holiday.name}</span>
              </span>
              <button
                type="button"
                onClick={() => {
                  if (window.confirm(`Remove ${holiday.name} (${holiday.date})?`)) {
                    remove.mutate(holiday.id);
                  }
                }}
                className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600"
                aria-label={`Remove ${holiday.name}`}
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

export default PublicHolidaysPanel;
