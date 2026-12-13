export default function PreferencesPage() {
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-4 py-12 sm:px-6">
      <div className="max-w-[42ch] text-center">
        <p className="text-[15px] font-medium text-ink">User preferences</p>
        <p className="mt-1.5 text-[13.5px] leading-relaxed text-ink-3">
          Default reporting currency and workspace preferences for new research
          runs will live here.
        </p>
      </div>
    </div>
  );
}
