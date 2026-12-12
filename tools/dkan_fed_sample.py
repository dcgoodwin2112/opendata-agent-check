#!/usr/bin/env python3
"""Load the sample federal catalogue (tools/fed_sample.py) into a local DKAN that ddev runs (docs/local-dkan.md).

    python3 tools/dkan_fed_sample.py SITE_DIR URL [--replace] [--clean]

SITE_DIR is the ddev project's directory, URL where it answers (https://NAME.ddev.site). The public datasets' files
are written under the site's public files, and the catalogue, with what else the load needs, in SITE_DIR/oac-sample,
which the site does not serve; the dictionaries become data-dictionary items; the catalogue is harvested from the file;
the queues are run until the tables are in the datastore; the non-public dataset is archived; a module of
one page (`oac_test`) gives the site a home page an anonymous visitor can read. Every step is a `ddev`
command run in SITE_DIR: no password is asked for or used. Loopback only: the URL must be a ddev.site name.

`--replace` reverts an earlier load of this sample (its harvest, its files, its dictionaries) first. `--clean` loads
the sample without its edge cases, for the run in which the checks they fail pass.
"""

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fed_sample  # noqa: E402

PLAN = "fed-sample"
FOLDER = "fed-sample"  # under the site's public files: the files a visitor may download
WORK = "oac-sample"    # in the site's directory, beside docroot: the catalogue, the dictionaries, the script
QUEUES = ("localize_import", "datastore_import", "post_import")
DICTIONARY_TYPE = "application/vnd.tableschema+json"

# Run inside the site by drush. Reads what this script wrote beside it; takes nothing from a request.
PHP = r"""<?php
$service = \Drupal::service('dkan.metastore.service');
$folder = __DIR__;
$task = $extra[0] ?? '';
if ($task === 'dictionaries') {
  foreach (glob("$folder/dictionaries/*.json") as $file) {
    $id = basename($file, '.json');
    $body = json_encode(['identifier' => $id, 'data' => json_decode(file_get_contents($file), TRUE)]);
    $item = $service->getValidMetadataFactory()->get($body, 'data-dictionary');
    try {
      $service->put('data-dictionary', $id, $item);
    }
    catch (\Exception $e) {
      // Not there yet, or there and the same: put refuses an item it would not change.
      try {
        $service->post('data-dictionary', $item);
      }
      catch (\Exception $e) {
      }
    }
    $service->publish('data-dictionary', $id);
    print "dictionary $id\n";
  }
}
elseif ($task === 'drop-dictionaries') {
  foreach (glob("$folder/dictionaries/*.json") as $file) {
    try {
      $service->delete('data-dictionary', basename($file, '.json'));
    }
    catch (\Exception $e) {
    }
  }
}
elseif ($task === 'archive') {
  $nodes = \Drupal::entityTypeManager()->getStorage('node');
  foreach (array_slice($extra, 1) as $uuid) {
    foreach ($nodes->loadByProperties(['uuid' => $uuid]) as $node) {
      $node->set('moderation_state', 'archived');
      $node->save();
      print "archived $uuid\n";
    }
  }
}
"""

# A module of one page: a fresh install's front page is an administrator's, and there is no content type to make
# one from. What follows the paragraph is the site's state `oac_test.home_extra` (tools: the state switcher).
MODULE = {
    "oac_test.info.yml": "name: 'opendata-agent-check test site'\ntype: module\ncore_version_requirement: ^10 || ^11\n"
                         "description: 'A home page for a local test site. Written by tools/dkan_fed_sample.py.'\n",
    "oac_test.routing.yml": "oac_test.home:\n  path: '/sample-home'\n  defaults:\n    _controller: '\\Drupal\\oac_test\\Controller\\Home::page'\n"
                            "    _title: 'Department of Examples open data (sample)'\n  requirements:\n    _access: 'TRUE'\n"
                            "oac_test.dataset:\n  path: '/dataset/{identifier}'\n  defaults:\n"
                            "    _controller: '\\Drupal\\oac_test\\Controller\\Home::dataset'\n    _title: 'Dataset'\n"
                            "  requirements:\n    _access: 'TRUE'\n",
    "src/Controller/Home.php": r"""<?php

namespace Drupal\oac_test\Controller;

use Drupal\Component\Utility\Xss;

/**
 * The test site's home page.
 */
class Home {

  public function page(): array {
    // The page changes with the site's state: the anonymous page cache would serve the page as it was.
    \Drupal::service('page_cache_kill_switch')->trigger();
    $extra = (string) \Drupal::state()->get('oac_test.home_extra', '');
    return [
      '#markup' => '<p>Sample data for testing: the department, its bureaus and every row are invented.</p>' . Xss::filterAdmin($extra),
      '#cache' => ['max-age' => 0],
    ];
  }

  /**
   * A dataset's page, rendered on the server: the site has no front end. JSON-LD where the state oac_test.json_ld is set.
   */
  public function dataset(string $identifier): array {
    \Drupal::service('page_cache_kill_switch')->trigger();
    try {
      $dataset = json_decode((string) \Drupal::service('dkan.metastore.service')->get('dataset', $identifier), TRUE);
    }
    catch (\Exception $e) {
      throw new \Symfony\Component\HttpKernel\Exception\NotFoundHttpException();
    }
    $links = [];
    foreach ($dataset['distribution'] ?? [] as $distribution) {
      $url = $distribution['downloadURL'] ?? $distribution['accessURL'] ?? NULL;
      if ($url) {
        $links[] = ['#type' => 'link', '#title' => $distribution['title'] ?? $url, '#url' => \Drupal\Core\Url::fromUri($url)];
      }
    }
    $page = [
      'title' => ['#type' => 'html_tag', '#tag' => 'h2', '#value' => $dataset['title'] ?? $identifier],
      'description' => ['#type' => 'html_tag', '#tag' => 'p', '#value' => $dataset['description'] ?? ''],
      'files' => ['#theme' => 'item_list', '#items' => $links],
      '#cache' => ['max-age' => 0],
    ];
    if (\Drupal::state()->get('oac_test.json_ld')) {
      $ld = ['@context' => 'https://schema.org', '@type' => 'Dataset', 'name' => $dataset['title'] ?? '',
        'description' => $dataset['description'] ?? '', 'identifier' => $identifier,
        'distribution' => array_map(fn($d) => ['@type' => 'DataDownload', 'contentUrl' => $d['downloadURL'] ?? '',
          'encodingFormat' => $d['mediaType'] ?? ''], $dataset['distribution'] ?? [])];
      if (!empty($dataset['license'])) {
        $ld['license'] = $dataset['license'];
      }
      $page['#attached']['html_head'][] = [['#tag' => 'script', '#attributes' => ['type' => 'application/ld+json'],
        '#value' => \Drupal\Core\Render\Markup::create(json_encode($ld, JSON_HEX_TAG | JSON_HEX_AMP))], 'oac_test_json_ld'];
    }
    return $page;
  }

}
""",
}


def ddev(site, *arguments, check=True) -> str:
    done = subprocess.run(["ddev", *arguments], cwd=site, capture_output=True, text=True)
    if check and done.returncode != 0:
        raise SystemExit(f"ddev {' '.join(arguments[:3])}: {done.stderr.strip()[-600:] or done.stdout.strip()[-600:]}")
    return done.stdout


def for_dkan(catalogue, url):
    """DKAN finds a table's dictionary by a distribution's describedBy, where that is a data-dictionary item of its own.
    Its dataset schema takes a publisher's parent as a name, where DCAT-US 1.1 takes an organisation: neither form is
    valid to both, so the parent is left out."""
    for dataset in catalogue["dataset"]:
        dataset["publisher"].pop("subOrganizationOf", None)
        for distribution in dataset.get("distribution", []):
            if "describedBy" in distribution:
                name = distribution["describedBy"].rsplit("/", 1)[1].removesuffix(".json")
                distribution.update(describedBy=f"{url}/api/1/metastore/schemas/data-dictionary/items/{name}", describedByType=DICTIONARY_TYPE)
    return catalogue


def main(argv) -> int:
    parser = argparse.ArgumentParser(description="Load the sample federal catalogue into a local DKAN that ddev runs.")
    parser.add_argument("site", help="the ddev project's directory")
    parser.add_argument("url", help="where the site answers, https://NAME.ddev.site")
    parser.add_argument("--replace", action="store_true", help="revert an earlier load of this sample first")
    parser.add_argument("--clean", action="store_true", help="the sample without its edge cases")
    options = parser.parse_args(argv)
    url = options.url.rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9-]+\.ddev\.site", url):
        raise SystemExit("the URL must be https://NAME.ddev.site: this loads a local site only")
    site = pathlib.Path(options.site).resolve()
    public = site / "docroot" / "sites" / "default" / "files"
    if not public.is_dir():
        raise SystemExit(f"{public} is not there: is {site} an installed ddev Drupal site with docroot/?")
    out, work = public / FOLDER, site / WORK
    inside = f"/var/www/html/{WORK}"
    if out.exists() or work.exists():
        if not options.replace:
            raise SystemExit(f"{work} or {out} is there: an earlier load. Give --replace to revert it and load again.")
        ddev(site, "drush", "dkan:harvest:revert", PLAN, check=False)
        ddev(site, "drush", "dkan:harvest:deregister", PLAN, "-y", check=False)
        ddev(site, "drush", "php:script", f"{inside}/load.php", "--", "drop-dictionaries", check=False)
        for folder in (out, work):  # this script's own folders, by their fixed names
            shutil.rmtree(folder, ignore_errors=True)

    catalogue, files, dictionaries, manifest = fed_sample.build(f"{url}/sites/default/files/{FOLDER}", cases=not options.clean)
    for_dkan(catalogue, url)
    (out / "files").mkdir(parents=True)
    (work / "dictionaries").mkdir(parents=True)
    (work / "data.json").write_text(json.dumps(catalogue, indent=2) + "\n", encoding="utf-8")
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (work / "load.php").write_text(PHP, encoding="utf-8")
    private = [identifier for identifier, entry in manifest.items() if "non-public" in entry["cases"]]
    withheld = {manifest[identifier]["csv"] for identifier in private}  # a non-public dataset's file is not put where a visitor can read it
    for name, body in files.items():
        if name not in withheld:
            (out / "files" / name).write_bytes(body)
    for name, dictionary in dictionaries.items():
        (work / "dictionaries" / name).write_text(json.dumps(dictionary) + "\n", encoding="utf-8")

    ddev(site, "drush", "config:set", "dkan_metastore.settings", "data_dictionary_mode", "reference", "-y")
    print(ddev(site, "drush", "php:script", f"{inside}/load.php", "--", "dictionaries").count("dictionary "), "dictionaries")
    ddev(site, "drush", "dkan:harvest:register", f"--identifier={PLAN}", f"--extract-uri=file://{inside}/data.json")
    print(ddev(site, "drush", "dkan:harvest:run", PLAN).strip()[-300:])
    for _ in range(4):  # a queue's work can add to the next one's, and to its own
        for queue in QUEUES:
            ddev(site, "drush", "queue:run", queue, check=False)
    print(ddev(site, "drush", "php:script", f"{inside}/load.php", "--", "archive", *private).strip())
    for name, text in MODULE.items():
        path = site / "docroot" / "modules" / "custom" / "oac_test" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    ddev(site, "drush", "pm:install", "oac_test", "-y")
    ddev(site, "drush", "config:set", "system.site", "page.front", "/sample-home", "-y")
    ddev(site, "drush", "search-api:index", check=False)
    ddev(site, "drush", "cache:rebuild")
    print(f"{len(catalogue['dataset'])} datasets harvested into {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
