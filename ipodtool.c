/*
 * ipodtool - minimal libgpod helper.
 *
 *   ipodtool list <mountpoint>
 *       prints one line per track: artist \t title \t album
 *
 *   ipodtool add <mountpoint> <playlist name>
 *       reads tracks from stdin, one per line, tab separated:
 *       path  artist  title  album  genre  track_nr  year  length_ms  bitrate_kbps  samplerate  filetype
 *       copies each file to the iPod, adds it to the master playlist and to
 *       <playlist name> (created if missing), then writes the database once.
 *       Existing tracks are never modified or removed.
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
    /* iPod Classic needs the FireWire GUID to sign the database (hash58). */
    const char *guid = getenv("IPOD_FWGUID");
    if (guid && *guid && !itdb_device_get_sysinfo(db->device, "FirewireGuid"))
        itdb_device_set_sysinfo(db->device, "FirewireGuid", guid);
    if (!itdb_device_get_sysinfo(db->device, "ModelNumStr"))
        itdb_device_set_sysinfo(db->device, "ModelNumStr", "xB029");
    return db;
}

static const char *s(const char *x) { return x ? x : ""; }

static int cmd_list(const char *mp)
{
    Itdb_iTunesDB *db = open_db(mp);
    for (GList *l = db->tracks; l; l = l->next) {
        Itdb_Track *t = l->data;
        printf("%s\t%s\t%s\n", s(t->artist), s(t->title), s(t->album));
    }
    itdb_free(db);
    return 0;
}

static char *field(char **save)
{
    char *f = strsep(save, "\t");
    return f ? f : "";
}

static int cmd_add(const char *mp, const char *plname)
{
    Itdb_iTunesDB *db = open_db(mp);
    Itdb_Playlist *mpl = itdb_playlist_mpl(db);
    Itdb_Playlist *pl = itdb_playlist_by_name(db, (gchar *)plname);
    if (!pl) {
        pl = itdb_playlist_new(plname, FALSE);
        itdb_playlist_add(db, pl, -1);
    }

    char line[16384];
    int added = 0, failed = 0;
    while (fgets(line, sizeof line, stdin)) {
        line[strcspn(line, "\r\n")] = 0;
        if (!*line) continue;
        char *save = line;
        char *path = field(&save), *artist = field(&save), *title = field(&save);
        char *album = field(&save), *genre = field(&save), *trk = field(&save);
        char *year = field(&save), *len = field(&save), *br = field(&save);
        char *sr = field(&save), *ftype = field(&save);

        struct stat st;
        if (stat(path, &st) != 0) { fprintf(stderr, "missing: %s\n", path); failed++; continue; }

        Itdb_Track *t = itdb_track_new();
        t->title = g_strdup(title);
        t->artist = g_strdup(artist);
        t->album = g_strdup(album);
        t->genre = g_strdup(genre);
        t->filetype = g_strdup(ftype);
        t->size = st.st_size;
        t->track_nr = atoi(trk);
        t->year = atoi(year);
        t->tracklen = atoi(len);
        t->bitrate = atoi(br);
        t->samplerate = atoi(sr);
        t->mediatype = ITDB_MEDIATYPE_AUDIO;
        t->time_added = time(NULL);
        t->time_modified = t->time_added;

        itdb_track_add(db, t, -1);
        GError *err = NULL;
        if (!itdb_cp_track_to_ipod(t, path, &err)) {
            fprintf(stderr, "copy failed: %s: %s\n", path, err ? err->message : "?");
            itdb_track_remove(t);
            failed++;
            continue;
        }
        itdb_playlist_add_track(mpl, t, -1);
        itdb_playlist_add_track(pl, t, -1);
        printf("added\t%s\n", path);
        fflush(stdout);
        added++;
    }

    if (added) {
        GError *err = NULL;
        if (!itdb_write(db, &err)) {
            fprintf(stderr, "error: cannot write iPod database: %s\n", err ? err->message : "?");
            itdb_free(db);
            return 1;
        }
    }
    printf("done\t%d added\t%d failed\n", added, failed);
    itdb_free(db);
    return failed ? 2 : 0;
}

int main(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "list")) return cmd_list(argv[2]);
    if (argc == 4 && !strcmp(argv[1], "add")) return cmd_add(argv[2], argv[3]);
    fprintf(stderr, "usage: ipodtool list <mount> | ipodtool add <mount> <playlist>\n");
    return 64;
}
