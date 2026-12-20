package fakes;
import android.content.SharedPreferences; import java.util.*;
public class Prefs implements SharedPreferences {
    private final Map<String, Object> m = new HashMap<>();
    public synchronized Map<String, ?> getAll() { return new HashMap<>(m); }
    public synchronized String getString(String k, String d) { Object o = m.get(k); return o == null ? d : (String) o; }
    @SuppressWarnings("unchecked") public synchronized Set<String> getStringSet(String k, Set<String> d) { Object o = m.get(k); return o == null ? d : (Set<String>) o; }
    public synchronized int getInt(String k, int d) { Object o = m.get(k); return o == null ? d : (Integer) o; }
    public synchronized long getLong(String k, long d) { Object o = m.get(k); return o == null ? d : (Long) o; }
    public synchronized float getFloat(String k, float d) { Object o = m.get(k); return o == null ? d : (Float) o; }
    public synchronized boolean getBoolean(String k, boolean d) { Object o = m.get(k); return o == null ? d : (Boolean) o; }
    public synchronized boolean contains(String k) { return m.containsKey(k); }
    public void registerOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener l) {}
    public void unregisterOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener l) {}
    public Editor edit() { return new Ed(); }
    private class Ed implements Editor {
        private final Map<String, Object> put = new LinkedHashMap<>(); private boolean clear;
        public Editor putString(String k, String v) { put.put(k, v); return this; }
        public Editor putStringSet(String k, Set<String> v) { put.put(k, v); return this; }
        public Editor putInt(String k, int v) { put.put(k, v); return this; }
        public Editor putLong(String k, long v) { put.put(k, v); return this; }
        public Editor putFloat(String k, float v) { put.put(k, v); return this; }
        public Editor putBoolean(String k, boolean v) { put.put(k, v); return this; }
        public Editor remove(String k) { put.put(k, null); return this; }
        public Editor clear() { clear = true; return this; }
        public boolean commit() { synchronized (Prefs.this) { if (clear) m.clear(); for (Map.Entry<String, Object> e : put.entrySet()) { if (e.getValue() == null) m.remove(e.getKey()); else m.put(e.getKey(), e.getValue()); } } return true; }
        public void apply() { commit(); }
    }
}
