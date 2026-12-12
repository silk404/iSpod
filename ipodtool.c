/*
 * ipodtool - small libgpod helper used by iSpod.
 *
 *   ipodtool list <mount>
 *       one line per track: dbid \t artist \t title \t album
 *
 *   ipodtool sync <mount>
 *       reads commands from stdin. Tracks already on the iPod are never changed or removed.
 *         T \t key \t path \t artist \t title \t album \t albumartist \t genre \t
 *             track_nr \t year \t length_ms \t bitrate \t samplerate \t filetype \t cover
 *             -> copy a new track to the iPod (cover may be empty)
 *         P \t R|N \t name \t item \t item ...
 *             -> R: rebuild playlist <name> (one iSpod made before) in this order.
 *                N: new playlist; if <name> is taken, "<name> (iSpod)" is used.
 *                An item is the key of a T line or "#<dbid>" of a track already on the iPod.
 *             prints "playlist \t name \t final name"
 *       prints "added \t key \t dbid" per copied track, then writes the database once.
 *
 * IPOD_FWGUID (0x + USB serial) is needed to sign the database of an iPod Classic.
 * IPOD_MODEL (e.g. xB029) tells libgpod the model when SysInfo is empty, so album art is written.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <gpod/itdb.h>

static Itdb_iTunesDB *open_db(const char *mp)
{
    GError *err = NULL;
    Itdb_iTunesDB *db = itdb_parse(mp, &err);
    if (!db) {
        fprintf(stderr, "error: cannot read iPod database: %s\n", err ? err->message : "?");
        exit(1);
    }
    const char *guid = getenv("IPOD_FWGUID");
    if (guid && *guid && !itdb_device_get_sysinfo(db->device, "FirewireGuid"))
        itdb_device_set_sysinfo(db->device, "FirewireGuid", guid);
    const char *model = getenv("IPOD_MODEL");   /* lets libgpod write album art */
    if (model && *model && !itdb_device_get_sysinfo(db->device, "ModelNumStr"))
        itdb_device_set_sysinfo(db->device, "ModelNumStr", model);
    return db;
}

static const char *s(const char *x) { return x ? x : ""; }

static int cmd_list(const char *mp)
{
    Itdb_iTunesDB *db = open_db(mp);
    for (GList *l = db->tracks; l; l = l->next) {
        Itdb_Track *t = l->data;
        printf("%llu\t%s\t%s\t%s\n", (unsigned long long)t->dbid, s(t->artist), s(t->title), s(t->album));
    }
    itdb_free(db);
    return 0;
}

static Itdb_Track *by_dbid(Itdb_iTunesDB *db, guint64 id)
{
    for (GList *l = db->tracks; l; l = l->next)
        if (((Itdb_Track *)l->data)->dbid == id) return l->data;
    return NULL;
}

static int cmd_sync(const char *mp)
{
    Itdb_iTunesDB *db = open_db(mp);
    Itdb_Playlist *mpl = itdb_playlist_mpl(db);
    GHashTable *added = g_hash_table_new_full(g_str_hash, g_str_equal, g_free, NULL);
    int n_added = 0, n_failed = 0, n_pl = 0, dirty = 0;
    char *line = NULL;
    size_t cap = 0;

    while (getline(&line, &cap, stdin) > 0) {
        line[strcspn(line, "\r\n")] = 0;
        gchar **f = g_strsplit(line, "\t", -1);
        guint nf = g_strv_length(f);

        if (nf >= 15 && !strcmp(f[0], "T")) {
            struct stat st;
            if (stat(f[2], &st) != 0) {
                fprintf(stderr, "missing: %s\n", f[2]);
                n_failed++;
                g_strfreev(f);
                continue;
            }
            Itdb_Track *t = itdb_track_new();
            t->artist = g_strdup(f[3]);
            t->title = g_strdup(f[4]);
            t->album = g_strdup(f[5]);
            t->albumartist = g_strdup(f[6]);
            t->genre = g_strdup(f[7]);
            t->track_nr = atoi(f[8]);
            t->year = atoi(f[9]);
            t->tracklen = atoi(f[10]);
            t->bitrate = atoi(f[11]);
            t->samplerate = atoi(f[12]);
            t->filetype = g_strdup(f[13]);
            t->size = st.st_size;
            t->mediatype = ITDB_MEDIATYPE_AUDIO;
            t->time_added = t->time_modified = time(NULL);
            if (*f[14]) itdb_track_set_thumbnails(t, f[14]);
            itdb_track_add(db, t, -1);
            GError *err = NULL;
            if (!itdb_cp_track_to_ipod(t, f[2], &err)) {
                fprintf(stderr, "copy failed: %s: %s\n", f[2], err ? err->message : "?");
                itdb_track_remove(t);
                n_failed++;
            } else {
                itdb_playlist_add_track(mpl, t, -1);
                g_hash_table_insert(added, g_strdup(f[1]), t);
                printf("added\t%s\t%llu\n", f[1], (unsigned long long)t->dbid);
                fflush(stdout);
                n_added++;
                dirty = 1;
            }
        } else if (nf >= 3 && !strcmp(f[0], "P")) {
            gchar *name = g_strdup(f[2]);
            Itdb_Playlist *old = itdb_playlist_by_name(db, name);
            if (old && f[1][0] == 'R' && !itdb_playlist_is_mpl(old) && !old->is_spl) {
                itdb_playlist_remove(old);
            } else {
                for (int n = 1; itdb_playlist_by_name(db, name); n++) {
                    g_free(name);
                    name = n == 1 ? g_strdup_printf("%s (iSpod)", f[2]) : g_strdup_printf("%s (iSpod %d)", f[2], n);
                }
            }
            Itdb_Playlist *pl = itdb_playlist_new(name, FALSE);
            itdb_playlist_add(db, pl, -1);
            printf("playlist\t%s\t%s\n", f[2], name);
            g_free(name);
            for (guint i = 3; i < nf; i++) {
                Itdb_Track *t = f[i][0] == '#'
                    ? by_dbid(db, g_ascii_strtoull(f[i] + 1, NULL, 10))
                    : g_hash_table_lookup(added, f[i]);
                if (t && !itdb_playlist_contains_track(pl, t))
                    itdb_playlist_add_track(pl, t, -1);
            }
            n_pl++;
            dirty = 1;
        }
        g_strfreev(f);
    }
    free(line);

    if (dirty) {
        GError *err = NULL;
        if (!itdb_write(db, &err)) {
            fprintf(stderr, "error: cannot write iPod database: %s\n", err ? err->message : "?");
            return 1;
        }
    }
    printf("done\t%d added\t%d failed\t%d playlists\n", n_added, n_failed, n_pl);
    g_hash_table_destroy(added);
    itdb_free(db);
    return n_failed ? 2 : 0;
}

int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "list")) return cmd_list(argv[2]);
    if (argc == 3 && !strcmp(argv[1], "sync")) return cmd_sync(argv[2]);
    fprintf(stderr, "usage: ipodtool list <mount> | ipodtool sync <mount> < commands\n");
    return 64;
}
