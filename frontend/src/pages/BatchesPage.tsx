import React, { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Batch, Facility, Medicine } from '../types/api';
import { DataBadge } from '../components/common/DataBadge';
import { useAuth } from '../context/AuthContext';
import { isOfficer, scopeFacilities } from '../utils/access';
import { inputDate } from '../utils/date';
import { medicineLabel } from '../utils/labels';
import {
  Building2,
  ChevronLeft,
  ChevronRight,
  Filter,
  Package,
  Pill,
} from 'lucide-react';

const PAGE_SIZE = 25;

function localDay(expiryDate: string): number {
  const [year, month, day] = expiryDate.split('-').map(Number);
  const target = new Date(year, month - 1, day);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target.getTime() - today.getTime()) / 86400000);
}

function expiryStatus(batch: Batch): 'Expired' | 'Expiring soon' | 'Valid' {
  if (batch.expired || batch.expiry_date < inputDate(new Date())) return 'Expired';
  if (localDay(batch.expiry_date) <= 90) return 'Expiring soon';
  return 'Valid';
}

function statusBadgeClass(status: 'Expired' | 'Expiring soon' | 'Valid'): string {
  if (status === 'Expired') return 'bg-red-50 text-red-700 border-red-500/50';
  if (status === 'Expiring soon') return 'bg-amber-50 text-amber-700 border-amber-500/50';
  return 'bg-emerald-50 text-emerald-700 border-emerald-500/50';
}

export const BatchesPage: React.FC = () => {
  const { user } = useAuth();
  const officer = isOfficer(user);
  const officerFacilityId = officer && user?.facility_id ? user.facility_id : '';
  const [batches, setBatches] = useState<Batch[]>([]);
  const [facilities, setFacilities] = useState<Facility[]>([]);
  const [medicines, setMedicines] = useState<Medicine[]>([]);
  const [facilityFilter, setFacilityFilter] = useState<string>(officerFacilityId);
  const [medicineFilter, setMedicineFilter] = useState<string>('');
  const [expiryFilter, setExpiryFilter] = useState<string>('90');
  const [page, setPage] = useState(1);
  const [pagination, setPagination] = useState({
    page: 1,
    page_size: PAGE_SIZE,
    total: 0,
    total_pages: 1,
  });
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  const [writeOffBatch, setWriteOffBatch] = useState<Batch | null>(null);
  const [writeOffQty, setWriteOffQty] = useState('');
  const [writeOffNote, setWriteOffNote] = useState('');
  const [writeOffStep, setWriteOffStep] = useState<'review' | 'confirm'>('review');
  const [writeOffError, setWriteOffError] = useState('');
  const [writeOffSaving, setWriteOffSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.getFacilities(), api.getMedicines()])
      .then(([facilityRes, medicineRes]) => {
        if (cancelled) return;
        setFacilities(scopeFacilities(user, facilityRes.data));
        setMedicines(medicineRes.data);
      })
      .catch((err: any) => {
        if (cancelled) return;
        setError(err?.message || 'Failed to load reference data.');
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError('');
    const params: {
      facility_id?: string;
      medicine_id?: string;
      expired: boolean;
      expiring_within_days?: number;
      page: number;
      page_size: number;
    } = {
      expired: expiryFilter === 'expired',
      page,
      page_size: PAGE_SIZE,
    };
    if (facilityFilter) params.facility_id = facilityFilter;
    if (medicineFilter) params.medicine_id = medicineFilter;
    if (expiryFilter !== 'expired') {
      params.expiring_within_days = Number(expiryFilter);
    }
    api
      .getBatches(params)
      .then((res) => {
        if (cancelled) return;
        setBatches(res.data);
        setPagination(
          res.pagination || {
            page,
            page_size: PAGE_SIZE,
            total: res.data.length,
            total_pages: 1,
          },
        );
      })
      .catch((err: any) => {
        if (cancelled) return;
        setBatches([]);
        setError(err?.message || 'Failed to load batches.');
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [facilityFilter, medicineFilter, expiryFilter, page, reloadKey]);

  const getFacilityName = (id: string) => facilities.find((f) => f.id === id)?.name || id;
  const getMedicineName = (id: string) => {
    const medicine = medicines.find((m) => m.id === id);
    return medicine ? medicineLabel(medicine) : id;
  };

  const canWriteOff = (batch: Batch) =>
    user?.role.code === 'ADMINISTRATOR' ||
    (officer && batch.facility_id === user?.facility_id);

  const openWriteOff = (batch: Batch) => {
    setWriteOffBatch(batch);
    setWriteOffQty(String(Number(batch.quantity)));
    setWriteOffNote('');
    setWriteOffStep('review');
    setWriteOffError('');
    setWriteOffSaving(false);
  };

  const closeWriteOff = () => {
    if (writeOffSaving) return;
    setWriteOffBatch(null);
    setWriteOffError('');
    setWriteOffStep('review');
  };

  const reviewWriteOff = () => {
    const quantity = Number(writeOffQty);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      setWriteOffError('Quantity must be greater than zero.');
      return;
    }
    setWriteOffError('');
    setWriteOffStep('confirm');
  };

  const confirmWriteOff = async () => {
    if (!writeOffBatch || writeOffSaving) return;
    const quantity = Number(writeOffQty);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      setWriteOffError('Quantity must be greater than zero.');
      setWriteOffStep('review');
      return;
    }
    setWriteOffSaving(true);
    setWriteOffError('');
    try {
      await api.createTransaction({
        facility_id: writeOffBatch.facility_id,
        medicine_id: writeOffBatch.medicine_id,
        transaction_type: 'ADJUSTMENT_OUT',
        quantity,
        transaction_date: inputDate(new Date()),
        batch_id: writeOffBatch.id,
        ...(writeOffNote.trim() ? { notes: writeOffNote.trim() } : {}),
      });
      setWriteOffBatch(null);
      setWriteOffStep('review');
      setWriteOffSaving(false);
      setReloadKey((value) => value + 1);
    } catch (err: any) {
      setWriteOffError(err?.message || 'Failed to write off batch.');
      setWriteOffSaving(false);
    }
  };

  return (
    <div className="p-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Batches & Expiry</h2>
          <p className="text-xs text-slate-500 mt-1">
            Track batch quantities and expiry dates, and write off damaged or expired stock
          </p>
        </div>
        <DataBadge type="CONFIRMED" label="SYNTHETIC BATCH STOCK" />
      </div>

      <div className="flex flex-wrap items-center gap-3 p-4 rounded-xl bg-white border border-slate-200">
        <div className="flex items-center gap-2 text-xs font-semibold text-slate-500">
          <Filter className="w-4 h-4 text-blue-700" />
          <span>Filters:</span>
        </div>
        <select
          aria-label="Facility filter"
          value={facilityFilter}
          onChange={(event) => {
            setFacilityFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          {!officer && <option value="">All Facilities</option>}
          {facilities.map((facility) => (
            <option key={facility.id} value={facility.id}>
              {facility.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Medicine filter"
          value={medicineFilter}
          onChange={(event) => {
            setMedicineFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="">All Medicines</option>
          {medicines.map((medicine) => (
            <option key={medicine.id} value={medicine.id}>
              {medicineLabel(medicine)}
            </option>
          ))}
        </select>
        <select
          aria-label="Expiry filter"
          value={expiryFilter}
          onChange={(event) => {
            setExpiryFilter(event.target.value);
            setPage(1);
          }}
          className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5 text-xs text-slate-900 focus:outline-none focus:border-indigo-500"
        >
          <option value="expired">Expired</option>
          <option value="30">Expiring within 30 days</option>
          <option value="60">Expiring within 60 days</option>
          <option value="90">Expiring within 90 days</option>
        </select>
      </div>

      {error ? (
        <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
          {error}
        </p>
      ) : isLoading ? (
        <div className="p-8 text-center text-slate-500 text-xs">Loading batches...</div>
      ) : batches.length === 0 ? (
        <div className="p-12 text-center bg-white rounded-xl border border-slate-200">
          <Package className="w-8 h-8 text-slate-500 mx-auto mb-2" />
          <h4 className="text-sm font-semibold text-slate-700">No Batches Found</h4>
          <p className="text-xs text-slate-500 mt-1">
            No batches with remaining stock match the selected filters.
          </p>
        </div>
      ) : (
        <>
          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 font-semibold border-b border-slate-200">
                <tr>
                  <th className="py-3 px-4">Batch Number</th>
                  <th className="py-3 px-4">Facility</th>
                  <th className="py-3 px-4">Medicine</th>
                  <th className="py-3 px-4">Quantity</th>
                  <th className="py-3 px-4">Expiry Date</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {batches.map((batch) => {
                  const status = expiryStatus(batch);
                  return (
                    <tr key={batch.id} className="hover:bg-slate-100/40 transition-colors">
                      <td className="py-3 px-4 font-semibold text-slate-900">{batch.batch_number}</td>
                      <td className="py-3 px-4 text-slate-700">
                        <div className="flex items-center gap-1.5">
                          <Building2 className="w-3.5 h-3.5 text-slate-500" />
                          <span>{getFacilityName(batch.facility_id)}</span>
                        </div>
                      </td>
                      <td className="py-3 px-4 text-slate-700">
                        <div className="flex items-center gap-1.5">
                          <Pill className="w-3.5 h-3.5 text-blue-700" />
                          <span>{getMedicineName(batch.medicine_id)}</span>
                        </div>
                      </td>
                      <td className="py-3 px-4 font-bold text-slate-900">{batch.quantity}</td>
                      <td className="py-3 px-4 text-slate-700">{batch.expiry_date}</td>
                      <td className="py-3 px-4">
                        <span
                          className={`px-2.5 py-1 rounded text-xs font-bold border ${statusBadgeClass(status)}`}
                        >
                          {status}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        {canWriteOff(batch) && (
                          <button
                            type="button"
                            onClick={() => openWriteOff(batch)}
                            className="px-3 py-1.5 rounded-lg bg-red-50 hover:bg-red-100 text-red-700 border border-red-200 text-xs font-semibold"
                          >
                            Write off
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>
              Page {page} of {pagination.total_pages} ({pagination.total} batches)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setPage((value) => Math.max(1, value - 1))}
                disabled={page <= 1}
                className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                Previous page
              </button>
              <button
                type="button"
                onClick={() => setPage((value) => value + 1)}
                disabled={page >= pagination.total_pages}
                className="px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              >
                Next page
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </>
      )}

      {writeOffBatch && (
        <div
          role="dialog"
          aria-label="Write off batch"
          className="fixed inset-0 z-50 bg-slate-950/55 flex items-center justify-center p-4"
        >
          <div className="bg-white rounded-xl shadow-2xl p-6 max-w-md w-full space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-lg font-bold text-slate-900">
                  {writeOffStep === 'review' ? 'Write off batch' : 'Confirm batch write-off'}
                </h3>
                <p className="text-xs text-slate-500 mt-1">
                  {writeOffBatch.batch_number} · {getFacilityName(writeOffBatch.facility_id)} ·{' '}
                  {getMedicineName(writeOffBatch.medicine_id)}
                </p>
              </div>
              <button
                type="button"
                aria-label="Close write-off dialog"
                onClick={closeWriteOff}
                disabled={writeOffSaving}
                className="text-slate-600 text-xl disabled:opacity-50"
              >
                ×
              </button>
            </div>

            {writeOffError && (
              <p role="alert" className="p-3 rounded-lg bg-red-50 text-red-700 text-xs">
                {writeOffError}
              </p>
            )}

            {writeOffStep === 'review' ? (
              <div className="space-y-3">
                <div>
                  <label htmlFor="write-off-quantity" className="block text-xs font-semibold text-slate-700 mb-1">
                    Quantity
                  </label>
                  <input
                    id="write-off-quantity"
                    aria-label="Quantity"
                    type="number"
                    min="0.01"
                    max={Number(writeOffBatch.quantity)}
                    step="0.01"
                    value={writeOffQty}
                    onChange={(event) => setWriteOffQty(event.target.value)}
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="write-off-note" className="block text-xs font-semibold text-slate-700 mb-1">
                    Note
                  </label>
                  <input
                    id="write-off-note"
                    aria-label="Note"
                    type="text"
                    value={writeOffNote}
                    onChange={(event) => setWriteOffNote(event.target.value)}
                    placeholder="Optional reason for write-off"
                    className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-900"
                  />
                </div>
                <div className="flex items-center justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={closeWriteOff}
                    disabled={writeOffSaving}
                    className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={reviewWriteOff}
                    className="px-3.5 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-semibold"
                  >
                    Review write-off
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <p className="text-xs text-slate-700">
                  This will remove {writeOffQty} units from batch {writeOffBatch.batch_number}. The
                  adjustment is recorded in the inventory ledger and cannot be undone.
                </p>
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setWriteOffError('');
                      setWriteOffStep('review');
                    }}
                    disabled={writeOffSaving}
                    className="px-3.5 py-2 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold disabled:opacity-50"
                  >
                    Back
                  </button>
                  <button
                    type="button"
                    onClick={confirmWriteOff}
                    disabled={writeOffSaving}
                    className="px-3.5 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-semibold disabled:opacity-50"
                  >
                    {writeOffSaving ? 'Writing off...' : 'Confirm write-off'}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
