import os
import orjson
from qtpy.QtGui import *
from qtpy.QtWidgets import *
from qtpy.QtCore import *
from .StateManager import StateManager
from .SettingsManager import SettingsManager
import re
import functools
import traceback
from .Helpers.TSHLocaleHelper import TSHLocaleHelper
from .Workers import Worker
from PIL import Image
from loguru import logger
import glob
import shutil

import requests


# Called for every character of every player widget, so results are kept until
# the folder changes
@functools.lru_cache(maxsize=256)
def _list_dir_cached(path, mtime):
    return tuple(sorted(os.listdir(path)))


def _list_dir(path):
    return _list_dir_cached(path, os.stat(path).st_mtime_ns)


@functools.lru_cache(maxsize=8192)
def _skin_files_cached(path, mtime, pattern):
    regex = re.compile(pattern)
    skin_files = {}
    for f in _list_dir_cached(path, mtime):
        match = regex.match(f)
        if match:
            skin_files[int(match.group(2) or 0)] = f
    return skin_files


def _skin_files(path, pattern):
    """{skin number: file name} of the files in path matching pattern."""
    return _skin_files_cached(path, os.stat(path).st_mtime_ns, pattern)


class TSHGameAssetManagerSignals(QObject):
    onLoad = Signal()
    onLoadAssets = Signal()
    json_error = Signal(str, str)  # title, detail


class TSHGameAssetManager(QObject):
    instance: "TSHGameAssetManager" = None

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.signals = TSHGameAssetManagerSignals()
        self.games = {}
        self.characters = {}
        self.variants = {}
        self.colors = []
        self.selectedGame = {}
        self.stockIcons = {}
        self.startgg_id_to_character = {}

        self.characterModel = QStandardItemModel()
        self.skinModels = {}
        self.variantModel = QStandardItemModel()
        self.colorModel = QStandardItemModel()
        self.stageModel = QStandardItemModel()
        self.stageModelWithBlank = QStandardItemModel()

        StateManager.Set(f"game", {})
        self.assetsLoaderLock = QMutex()
        self.assetsLoaderThread = None
        self.thumbnailSettingsLoaded = False
        self.threadpool = QThreadPool()
        self.workers = []

        self.skinLoaderLock = QMutex()

    def UiMounted(self):
        self.DownloadStartGGCharacters()
        self.LoadGames()

    def DownloadStartGGCharacters(self):
        class DownloaderThread(QThread):
            def run(self):
                try:
                    url = 'https://api.start.gg/characters'
                    r = requests.get(url, allow_redirects=True)
                    r_json = orjson.dumps(orjson.loads(
                        r.text), option=orjson.OPT_INDENT_2)

                    open('./assets/characters.json.tmp', 'wb').write(r_json)

                    try:
                        # Test if downloaded JSON is valid
                        orjson.loads(open('./assets/characters.json.tmp').read())

                        # Remove old file, overwrite with new one
                        os.remove('./assets/characters.json')
                        os.rename(
                            './assets/characters.json.tmp',
                            './assets/characters.json'
                        )

                        logger.info("startgg characters file updated")
                    except:
                        logger.error("Characters file download failed")
                except Exception as e:
                    logger.error(
                        "Could not update /assets/characters.json: "+str(e))
        thread = DownloaderThread(self)
        thread.start()

    def LoadGames(self):
        class GameLoaderThread(QThread):
            def run(self):
                with StateManager.SaveBlock():
                    self.parent().games = {}

                    gameDirs = os.listdir("./user_data/games/")

                    for game in gameDirs:
                        if os.path.isfile("./user_data/games/"+game+"/base_files/config.json"):
                            path = f"./user_data/games/{game}/base_files/config.json"
                            with open(path, "rb") as f:
                                try:
                                    self.parent().games[game] = orjson.loads(f.read())
                                except Exception as e:
                                    logger.error(f"JSON error in {path}: {e}")
                                    self.parent().signals.json_error.emit(
                                        QApplication.translate("app", "Invalid JSON file"),
                                        f"{path}\n\n{e}",
                                    )
                                    continue

                            # Try logo_small, if it doesn't exist use logo
                            # Store path only — QPixmap/QIcon must be created on the main thread
                            if os.path.isfile("./user_data/games/"+game+"/base_files/logo_small.png"):
                                self.parent().games[game]["logo_path"] = \
                                    "./user_data/games/"+game+"/base_files/logo_small.png"
                            elif os.path.isfile("./user_data/games/"+game+"/base_files/logo.png"):
                                self.parent().games[game]["logo_path"] = \
                                    "./user_data/games/"+game+"/base_files/logo.png"

                            self.parent().games[game]["assets"] = {}
                            self.parent(
                            ).games[game]["path"] = "./user_data/games/"+game+"/"

                            assetDirs = os.listdir("./user_data/games/"+game)
                            assetDirs += ["base_files/" +
                                          f for f in os.listdir("./user_data/games/"+game+"/base_files/")]

                            for dir in assetDirs:
                                if os.path.isdir("./user_data/games/"+game+"/"+dir):
                                    if os.path.isfile("./user_data/games/"+game+"/"+dir+"/config.json"):
                                        logger.info(
                                            "Found asset config for ["+game+"]["+dir+"]")
                                        asset_path = f"./user_data/games/{game}/{dir}/config.json"
                                        with open(asset_path, "rb") as f:
                                            try:
                                                self.parent().games[game]["assets"][dir] = \
                                                    orjson.loads(f.read())
                                            except Exception as e:
                                                logger.error(f"JSON error in {asset_path}: {e}")
                                                self.parent().signals.json_error.emit(
                                                    QApplication.translate("app", "Invalid JSON file"),
                                                    f"{asset_path}\n\n{e}",
                                                )
                                    else:
                                        logger.warning(
                                            "No config file for "+game+" - "+dir)

                            # Load translated names
                            # Translate game name
                            locale = TSHLocaleHelper.programLocale
                            if locale.replace('-', '_') in self.parent().games[game].get("locale", {}):
                                game_name = self.parent(
                                ).games[game]["locale"][locale.replace('-', '_')].get("name")
                                if game_name:
                                    self.parent(
                                    ).games[game]["name"] = game_name
                            elif locale.split('-')[0] in self.parent().games[game].get("locale", {}):
                                game_name = self.parent(
                                ).games[game]["locale"][locale.split('-')[0]].get("name")
                                if game_name:
                                    self.parent(
                                    ).games[game]["name"] = game_name

                            # Add alternate versions as separate selectable game entries
                            for alt_idx, alt in enumerate(self.parent().games[game].get("alternate_versions", [])):
                                alt_key = f"{game}__alt_{alt_idx}"
                                alt_entry = dict(self.parent().games[game])
                                alt_entry.update(alt)
                                alt_entry["base_game_dir"] = game
                                alt_entry["mods_active_default"] = True
                                alt_entry["alternate_versions"] = []  # avoid recursive expansion
                                alt_logo_file = alt.get("logo_path", "")
                                if alt_logo_file:
                                    alt_logo_path = f"./user_data/games/{game}/base_files/{alt_logo_file}"
                                    alt_entry["logo_path"] = alt_logo_path if os.path.isfile(alt_logo_path) \
                                        else self.parent().games[game].get("logo_path")
                                self.parent().games[alt_key] = alt_entry
                        else:
                            logger.info("Game config for "+game+" doesn't exist.")
                    # print(self.parent().games)
                    self.parent().signals.onLoadAssets.emit()

        gameLoaderThread = GameLoaderThread(self)
        gameLoaderThread.start()

    def SetGameFromStartGGId(self, gameid):
        if len(self.games.keys()) == 0:
            return

        for i, game in enumerate(self.games.values()):
            if str(game.get("smashgg_game_id", "")) == str(gameid):
                self.LoadGameAssets(i+1)
                break

    def SetGameFromIGDBId(self, igdb_id):
        if len(self.games.keys()) == 0:
            return

        for i, game in enumerate(self.games.values()):
            if str(game.get("igdb_game_id", "")) == str(igdb_id):
                self.LoadGameAssets(i+1)
                break

    def CopyCSS(self, game):
        # Make dir if doesn't exists
        css_dir_path = "./out/css"
        if not os.path.isdir(css_dir_path):
            os.mkdir(css_dir_path)

        # Empty dir and remove all CSS
        try:
            list_current_files = glob.glob(f"{css_dir_path}/*.css")
        except OSError as e:
            logger.error(f"Error listing CSS files in {css_dir_path}: {e}")
            list_current_files = []
        for file_path in list_current_files:
            try:
                os.remove(file_path)
            except OSError as e:
                logger.error(f"Error removing CSS file {file_path}: {e}")

        # Copy game CSS files
        game_css_path = f"./user_data/games/{game}/base_files/css"
        if os.path.isdir(game_css_path):
            try:
                list_game_css_files = glob.glob(f"{game_css_path}/*.css")
            except OSError as e:
                logger.error(f"Error listing CSS files in {game_css_path}: {e}")
                list_game_css_files = []
            for file_path in list_game_css_files:
                logger.info("Copying CSS file: "+file_path)
                try:
                    shutil.copy(file_path, css_dir_path)
                except OSError as e:
                    logger.error(f"Error copying CSS file {file_path}: {e}")

        logger.info("Game CSS file copy complete")

    def GetStagePacks(self):
        """{folder: config} of the selected game's stage picture packs."""
        packs = {}
        for key, asset in self.selectedGame.get("assets", {}).items():
            if "stage_icon" in asset.get("type", ""):
                packs[key] = asset
        return packs

    def GetStagePack(self):
        """Folder of the pack in use: the user's choice, else "stage_icon", else any."""
        packs = self.GetStagePacks()
        chosen = SettingsManager.Get(
            f'stage_asset_pack.{self.selectedGame.get("codename")}')
        for key in (chosen, "stage_icon"):
            if key in packs:
                return key
        return next(iter(sorted(packs)), None)

    def SetStagePack(self, key):
        """Switches the stage pictures of the loaded game, without reloading it
        (a reload would clear the ruleset being edited)."""
        SettingsManager.Set(
            f'stage_asset_pack.{self.selectedGame.get("codename")}', key)
        self.ApplyStagePack(self.stagesGameDir)

        paths = {stage.get("codename"): stage.get("path")
                 for stage in self.stages.values() if stage.get("codename")}

        for model in (self.stageModel, self.stageModelWithBlank):
            for row in range(model.rowCount()):
                item = model.item(row)
                data = item.data(Qt.ItemDataRole.UserRole)
                if not data or data.get("codename") not in paths:
                    continue
                data["path"] = paths[data.get("codename")]
                item.setData(data, Qt.ItemDataRole.UserRole)
                worker = Worker(self.LoadStageImage, *[data, item])
                worker.signals.result.connect(self.LoadStageImageComplete)
                self.threadpool.start(worker)

        StateManager.Set("game.stages", {
            v.get("codename"): v
            for v in self.stages.values()
            if v.get("codename")
        })

    def ApplyStagePack(self, game_dir):
        """Points each stage to its picture. A stage missing from the chosen
        pack falls back to the other packs."""
        self.stagesGameDir = game_dir
        packs = self.GetStagePacks()
        chosen = self.GetStagePack()
        order = sorted(packs, key=lambda key: (key != chosen, key != "stage_icon", key))

        for stage in self.stages.values():
            stage.pop("path", None)

            candidates = [
                './user_data/games/' + game_dir + '/' + key + '/' + packs[key].get("prefix", "")
                + stage.get("codename", "") + packs[key].get("postfix", "") + ".png"
                for key in order
            ]
            if candidates:
                stage["path"] = next(
                    (path for path in candidates if os.path.exists(path)), candidates[0])

    def LoadGameAssets(self, game: int = 0, async_mode=True, mods_active=False, mods_reload_mode=False):
        class AssetsLoaderThread(QThread):
            def __init__(self, parent=...) -> None:
                super().__init__(parent)
                self.game = None
                self.lock = None
                self.mods_active = False
                self.mods_reload_mode = False

            def run(self):
                self.lock.lock()
                try:
                    game = self.game

                    if len(self.parent().games.keys()) == 0:
                        return

                    if game == 0 or game == None:
                        game = ""
                    else:
                        game = list(self.parent().games.keys())[game-1]

                    _game_meta = self.parent().games.get(game, {})
                    game_dir = _game_meta.get("base_game_dir", game)
                    if _game_meta.get("mods_active_default") and not self.mods_active:
                        self.mods_active = True

                    # Game is already loaded
                    if game == self.parent().selectedGame.get("codename") and (not self.mods_reload_mode):
                        self.parent().threadpool.waitForDone()
                        return

                    logger.info("Changed to game: "+game)

                    self.parent().CopyCSS(game_dir)

                    gameObj = self.parent().games.get(game, {})
                    self.parent().selectedGame = gameObj
                    gameObj["codename"] = game

                    if gameObj != None:
                        self.parent().characters = gameObj.get("character_to_codename", {})
                        self.parent().variants = gameObj.get("variant_to_codename", {})
                        self.parent().colors = gameObj.get("preset_colors", [])

                        assetsKey = ""
                        if len(list(gameObj.get("assets", {}).keys())) > 0:
                            assetsKey = list(gameObj.get(
                                "assets", {}).keys())[0]

                        for asset in list(gameObj.get("assets", {}).keys()):
                            if "icon" in gameObj["assets"][asset].get("type", ""):
                                assetsKey = asset
                                break

                        assetsObj = gameObj.get(
                            "assets", {}).get(assetsKey, None)
                        files = sorted(os.listdir(
                            './user_data/games/'+game_dir+'/'+assetsKey))

                        self.parent().stockIcons = {}

                        for c in self.parent().characters.keys():
                            self.parent().stockIcons[c] = {}

                            pattern = re.compile(f'({assetsObj.get("prefix", "")})({self.parent().characters[c].get("codename")})({assetsObj.get("postfix", "")})([0-9]*)\\.([A-Za-z0-9]+)')
                            filteredFiles = \
                                [f for f in files if pattern.match(f)]


                            if len(filteredFiles) == 0:
                                # Store path only — QImage must be created on the main thread
                                self.parent().stockIcons[c][0] = './assets/icons/cancel.svg'

                            for i, f in enumerate(filteredFiles):
                                numberStart = f.rfind(
                                    assetsObj.get("postfix", "")) + len(assetsObj.get("postfix", ""))
                                numberEnd = f.rfind(".")
                                number = 0
                                try:
                                    number = int(f[numberStart:numberEnd])
                                except:
                                    logger.error(f)
                                    pass
                                # Store path only — QImage must be created on the main thread
                                self.parent().stockIcons[c][number] = \
                                    './user_data/games/'+game_dir+'/'+assetsKey+'/'+f

                        logger.info("Loaded stock icons")

                        self.parent().skins = {}

                        packSkinMask = {}

                        widths = {}
                        heights = {}

                        for c in self.parent().characters.keys():
                            self.parent().skins[c] = {}
                            for assetsKey in list(gameObj["assets"].keys()):
                                asset = gameObj["assets"][assetsKey]

                                files = _list_dir(
                                    './user_data/games/'+game_dir+'/'+assetsKey)

                                pattern = re.compile(f'({asset.get("prefix", "")})({self.parent().characters[c].get("codename")})({asset.get("postfix", "")})([0-9]*)\\.([A-Za-z0-9]+)')
                                filteredFiles = \
                                    [f for f in files if pattern.match(f)]

                                for f in filteredFiles:
                                    numberStart = f.rfind(
                                        asset.get("postfix", "")) + len(asset.get("postfix", ""))
                                    numberEnd = f.rfind(".")
                                    number = 0
                                    try:
                                        number = int(f[numberStart:numberEnd])
                                    except:
                                        pass
                                    self.parent().skins[c][number] = True

                                    if c not in packSkinMask:
                                        packSkinMask[c] = {}

                                    if assetsKey not in packSkinMask[c]:
                                        packSkinMask[c][assetsKey] = set()

                                    packSkinMask[c][assetsKey].add(number)

                            logger.info("Character "+c+" has " +
                                        str(len(self.parent().skins[c]))+" skins")

                        # Set average size
                        for assetsKey in list(gameObj.get("assets", {}).keys()):
                            if assetsKey != "base_files" and assetsKey not in ["stage_icon", "variant_icon"]:
                                try:
                                    if len(widths.get(assetsKey, [])) > 0 and len(heights.get(assetsKey, [])) > 0:
                                        gameObj["assets"][assetsKey]["average_size"] = assetsObj.get("average_size")
                                except:
                                    logger.error(traceback.format_exc())

                        # Set complete
                        for assetsKey in list(gameObj.get("assets", {}).keys()):
                            try:
                                complete = True

                                for c in self.parent().characters.keys():
                                    if "random" in c.lower():
                                        continue
                                    for skin in self.parent().skins[c].keys():
                                        if assetsKey not in packSkinMask[c] or skin not in packSkinMask[c][assetsKey]:
                                            complete = False
                                            break

                                gameObj["assets"][assetsKey]["complete"] = complete
                            except:
                                logger.error(traceback.format_exc())

                        # Get biggest complete pack
                        assetsKey = "base_files/icon"
                        biggestAverage = 0

                        for asset in list(gameObj.get("assets", {}).keys()):
                            if gameObj["assets"][asset].get("complete") and gameObj["assets"][asset].get("average_size") and asset not in ["stage_icon", "variant_icon"]:
                                size = sum(gameObj["assets"][asset].get(
                                    "average_size").values())

                                if size > biggestAverage:
                                    assetsKey = asset
                                    biggestAverage = size

                        self.parent().biggestCompletePack = assetsKey
                        logger.info("Biggest complete assets: " + assetsKey)

                        # Stage pictures, from the pack chosen for this game
                        self.parent().stages = gameObj.get("stage_to_codename", {})
                        self.parent().ApplyStagePack(game_dir)
                        for s in self.parent().stages.keys():
                            self.parent().stages[s]["name"] = s

                        # Load translations
                        try:
                            for c in self.parent().characters.keys():
                                display_name = c
                                export_name = c
                                en_name = c

                                if self.parent().characters[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent().characters[c]["locale"]:
                                        display_name = self.parent().characters[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().characters[c]["locale"]:
                                        display_name = self.parent().characters[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent().characters[c]["locale"]:
                                        display_name = self.parent().characters[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent().characters[c]["locale"]:
                                        export_name = self.parent().characters[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().characters[c]["locale"]:
                                        export_name = self.parent().characters[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent().characters[c]["locale"]:
                                        export_name = self.parent().characters[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent(
                                ).characters[c]["display_name"] = display_name
                                self.parent(
                                ).characters[c]["export_name"] = export_name
                                self.parent(
                                ).characters[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                        
                        # Load translations for variants
                        try:
                            for c in self.parent().variants.keys():
                                display_name = c
                                export_name = c
                                en_name = c

                                if self.parent().variants[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent().variants[c]["locale"]:
                                        display_name = self.parent().variants[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().variants[c]["locale"]:
                                        display_name = self.parent().variants[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent().variants[c]["locale"]:
                                        display_name = self.parent().variants[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent().variants[c]["locale"]:
                                        export_name = self.parent().variants[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().variants[c]["locale"]:
                                        export_name = self.parent().variants[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent().variants[c]["locale"]:
                                        export_name = self.parent().variants[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent(
                                ).variants[c]["display_name"] = display_name
                                self.parent(
                                ).variants[c]["export_name"] = export_name
                                self.parent(
                                ).variants[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                        # Load translations for colors
                        try:
                            for c in range(len(self.parent().colors)):
                                display_name = self.parent().colors[c].get("name")
                                export_name = self.parent().colors[c].get("name")
                                en_name = self.parent().colors[c].get("name")

                                if self.parent().colors[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent().colors[c]["locale"]:
                                        display_name = self.parent().colors[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().colors[c]["locale"]:
                                        display_name = self.parent().colors[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent().colors[c]["locale"]:
                                        display_name = self.parent().colors[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent().colors[c]["locale"]:
                                        export_name = self.parent().colors[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent().colors[c]["locale"]:
                                        export_name = self.parent().colors[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent().colors[c]["locale"]:
                                        export_name = self.parent().colors[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent(
                                ).colors[c]["display_name"] = display_name
                                self.parent(
                                ).colors[c]["export_name"] = export_name
                                self.parent(
                                ).colors[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                    with StateManager.SaveBlock():
                        StateManager.Set(f"game", {
                            "name": self.parent().selectedGame.get("name"),
                            "smashgg_id": self.parent().selectedGame.get("smashgg_game_id"),
                            "codename": self.parent().selectedGame.get("codename"),
                            "logo": self.parent().selectedGame.get("logo_path") or self.parent().selectedGame.get("path", "")+"/base_files/logo.png",
                            "defaults": self.parent().selectedGame.get("defaults"),
                            "mods_active": self.mods_active,
                            "has_stages": bool(self.parent().selectedGame.get("stage_to_codename")),
                            "has_variants": bool(self.parent().selectedGame.get("variant_to_codename")),
                            "has_colors": bool(self.parent().selectedGame.get("preset_colors")),
                            "igdb_id": self.parent().selectedGame.get("igdb_game_id")
                        })

                        self.parent().has_modded_content = False
                        self.parent().UpdateCharacterModel(self.mods_active)
                        self.parent().UpdateSkinModel()
                        self.parent().UpdateVariantModel(self.mods_active)
                        self.parent().UpdateColorModel()
                        self.parent().UpdateStageModel(self.mods_active)

                        StateManager.Set(f"game.has_modded_content", self.parent().has_modded_content)

                        self.parent().signals.onLoad.emit()
                except:
                    logger.error(traceback.format_exc())
                finally:
                    self.parent().threadpool.waitForDone()
                    self.lock.unlock()

        class AssetsLoader():
            def __init__(self, parent=...) -> None:
                self.parent = parent
                self.game = None

            def run(self, mods_active=False, mods_reload_mode=False):
                try:
                    game = self.game

                    if len(self.parent.games.keys()) == 0:
                        return

                    if game == 0 or game == None:
                        game = ""
                    else:
                        game = list(self.parent.games.keys())[game-1]

                    _game_meta = self.parent.games.get(game, {})
                    game_dir = _game_meta.get("base_game_dir", game)
                    if _game_meta.get("mods_active_default") and not mods_active:
                        mods_active = True

                    # Game is already loaded
                    if game == self.parent.selectedGame.get("codename") and (not mods_reload_mode):
                        return

                    logger.info("Changed to game: "+game)

                    self.parent.CopyCSS(game_dir)

                    gameObj = self.parent.games.get(game, {})
                    self.parent.selectedGame = gameObj
                    gameObj["codename"] = game

                    if gameObj != None:
                        self.parent.characters = gameObj.get("character_to_codename", {})
                        self.parent.variants = gameObj.get("variant_to_codename", {})
                        self.parent.colors = gameObj.get("preset_colors", {})

                        assetsKey = ""
                        if len(list(gameObj.get("assets", {}).keys())) > 0:
                            assetsKey = list(gameObj.get(
                                "assets", {}).keys())[0]

                        for asset in list(gameObj.get("assets", {}).keys()):
                            if "icon" in gameObj["assets"][asset].get("type", ""):
                                assetsKey = asset
                                break

                        assetsObj = gameObj.get(
                            "assets", {}).get(assetsKey, None)
                        files = sorted(os.listdir(
                            './user_data/games/'+game_dir+'/'+assetsKey))

                        self.parent.stockIcons = {}

                        for c in self.parent.characters.keys():
                            self.parent.stockIcons[c] = {}

                            pattern = re.compile(f'({assetsObj.get("prefix", "")})({self.parent().characters[c].get("codename")})({assetsObj.get("postfix", "")})([0-9]*)\\.([A-Za-z0-9]+)')
                            filteredFiles = \
                                [f for f in files if pattern.match(f)]

                            if len(filteredFiles) == 0:
                                # Store path only — QImage must be created on the main thread
                                self.parent.stockIcons[c][0] = './assets/icons/cancel.svg'

                            for i, f in enumerate(filteredFiles):
                                numberStart = f.rfind(
                                    assetsObj.get("postfix", "")) + len(assetsObj.get("postfix", ""))
                                numberEnd = f.rfind(".")
                                number = 0
                                try:
                                    number = int(f[numberStart:numberEnd])
                                except:
                                    logger.error(f)
                                    pass
                                # Store path only — QImage must be created on the main thread
                                self.parent.stockIcons[c][number] = \
                                    './user_data/games/'+game_dir+'/'+assetsKey+'/'+f

                        logger.info("Loaded stock icons")

                        self.parent.skins = {}

                        packSkinMask = {}

                        widths = {}
                        heights = {}

                        for c in self.parent.characters.keys():
                            self.parent.skins[c] = {}
                            for assetsKey in list(gameObj["assets"].keys()):
                                asset = gameObj["assets"][assetsKey]

                                files = _list_dir(
                                    './user_data/games/'+game_dir+'/'+assetsKey)

                                pattern = re.compile(f'({asset.get("prefix", "")})({self.parent().characters[c].get("codename")})({asset.get("postfix", "")})([0-9]*)\\.([A-Za-z0-9]+)')
                                filteredFiles = \
                                    [f for f in files if pattern.match(f)]

                                for f in filteredFiles:
                                    numberStart = f.rfind(
                                        asset.get("postfix", "")) + len(asset.get("postfix", ""))
                                    numberEnd = f.rfind(".")
                                    number = 0
                                    try:
                                        number = int(f[numberStart:numberEnd])
                                    except:
                                        pass
                                    self.parent.skins[c][number] = True

                                    if c not in packSkinMask:
                                        packSkinMask[c] = {}

                                    if assetsKey not in packSkinMask[c]:
                                        packSkinMask[c][assetsKey] = set()

                                    packSkinMask[c][assetsKey].add(number)

                            logger.info("Character "+c+" has " +
                                        str(len(self.parent.skins[c]))+" skins")

                        # Set average size
                        for assetsKey in list(gameObj.get("assets", {}).keys()):
                            if assetsKey != "base_files" and assetsKey not in ["stage_icon", "variant_icon"]:
                                try:
                                    if len(widths.get(assetsKey, [])) > 0 and len(heights.get(assetsKey, [])) > 0:
                                        gameObj["assets"][assetsKey]["average_size"] = assetsObj.get("average_size")
                                except:
                                    logger.error(traceback.format_exc())

                        # Set complete
                        for assetsKey in list(gameObj.get("assets", {}).keys()):
                            try:
                                complete = True

                                for c in self.parent.characters.keys():
                                    if "random" in c.lower():
                                        continue
                                    for skin in self.parent.skins[c].keys():
                                        if assetsKey not in packSkinMask[c] or skin not in packSkinMask[c][assetsKey]:
                                            complete = False
                                            break

                                gameObj["assets"][assetsKey]["complete"] = complete
                            except:
                                logger.error(traceback.format_exc())

                        # Get biggest complete pack
                        assetsKey = "base_files/icon"
                        biggestAverage = 0

                        for asset in list(gameObj.get("assets", {}).keys()):
                            if gameObj["assets"][asset].get("complete") and gameObj["assets"][asset].get("average_size") and asset not in ["stage_icon", "variant_icon"]:
                                size = sum(gameObj["assets"][asset].get(
                                    "average_size").values())

                                if size > biggestAverage:
                                    assetsKey = asset
                                    biggestAverage = size

                        self.parent.biggestCompletePack = assetsKey
                        logger.info("Biggest complete assets: " + assetsKey)

                        # Stage pictures, from the pack chosen for this game
                        self.parent.stages = gameObj.get("stage_to_codename", {})
                        self.parent.ApplyStagePack(game_dir)
                        for s in self.parent.stages.keys():
                            self.parent.stages[s]["name"] = s

                        # Load translations
                        try:
                            for c in self.parent.characters.keys():
                                display_name = c
                                export_name = c
                                en_name = c

                                if self.parent.characters[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent.characters[c]["locale"]:
                                        display_name = self.parent.characters[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.characters[c]["locale"]:
                                        display_name = self.parent.characters[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent.characters[c]["locale"]:
                                        display_name = self.parent.characters[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent.characters[c]["locale"]:
                                        export_name = self.parent.characters[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.characters[c]["locale"]:
                                        export_name = self.parent.characters[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent.characters[c]["locale"]:
                                        export_name = self.parent.characters[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent.characters[c]["display_name"] = display_name
                                self.parent.characters[c]["export_name"] = export_name
                                self.parent.characters[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                        
                        # Load translations for variants
                        try:
                            for c in self.parent.variants.keys():
                                display_name = c
                                export_name = c
                                en_name = c

                                if self.parent.variants[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent.variants[c]["locale"]:
                                        display_name = self.parent.variants[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.variants[c]["locale"]:
                                        display_name = self.parent.variants[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent.variants[c]["locale"]:
                                        display_name = self.parent.variants[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent.variants[c]["locale"]:
                                        export_name = self.parent.variants[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.variants[c]["locale"]:
                                        export_name = self.parent.variants[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent.variants[c]["locale"]:
                                        export_name = self.parent.variants[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent.variants[c]["display_name"] = display_name
                                self.parent.variants[c]["export_name"] = export_name
                                self.parent.variants[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                        # Load translations for colors
                        try:
                            for c in self.parent.colors.keys():
                                display_name = c
                                export_name = c
                                en_name = c

                                if self.parent.colors[c].get("locale"):
                                    locale = TSHLocaleHelper.programLocale
                                    if locale.replace("-", "_") in self.parent.colors[c]["locale"]:
                                        display_name = self.parent.colors[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.colors[c]["locale"]:
                                        display_name = self.parent.colors[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in self.parent.colors[c]["locale"]:
                                        display_name = self.parent.colors[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.programLocale)]

                                    locale = TSHLocaleHelper.exportLocale
                                    if locale.replace("-", "_") in self.parent.colors[c]["locale"]:
                                        export_name = self.parent.colors[
                                            c]["locale"][locale.replace("-", "_")]
                                    elif re.split("-|_", locale)[0] in self.parent.colors[c]["locale"]:
                                        export_name = self.parent.colors[
                                            c]["locale"][re.split("-|_", locale)[0]]
                                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in self.parent.colors[c]["locale"]:
                                        export_name = self.parent.colors[c]["locale"][TSHLocaleHelper.GetRemaps(
                                            TSHLocaleHelper.exportLocale)]

                                self.parent.colors[c]["display_name"] = display_name
                                self.parent.colors[c]["export_name"] = export_name
                                self.parent.colors[c]["en_name"] = en_name
                        except:
                            logger.error(traceback.format_exc())

                    StateManager.Set(f"game", {
                        "name": self.parent.selectedGame.get("name"),
                        "smashgg_id": self.parent.selectedGame.get("smashgg_game_id"),
                        "codename": self.parent.selectedGame.get("codename"),
                        "logo": self.parent.selectedGame.get("logo_path") or self.parent.selectedGame.get("path", "")+"/base_files/logo.png",
                        "defaults": self.parent.selectedGame.get("defaults"),
                        "mods_active": mods_active,
                        "has_stages": bool(self.parent.selectedGame.get("stage_to_codename")),
                        "has_variants": bool(self.parent.selectedGame.get("variant_to_codename")),
                        "has_colors": bool(self.parent.selectedGame.get("preset_colors")),
                        "igdb_id": self.parent.selectedGame.get("igdb_game_id")
                    })

                    self.parent.has_modded_content = False
                    self.parent.UpdateCharacterModel(mods_active)
                    self.parent.UpdateSkinModel()
                    self.parent.UpdateVariantModel(mods_active)
                    self.parent.UpdateColorModel()
                    self.parent.UpdateStageModel(mods_active)

                    StateManager.Set(f"game.has_modded_content", self.parent.has_modded_content)
                    
                    self.parent.signals.onLoad.emit()
                except:
                    logger.error(traceback.format_exc())

        self.thumbnailSettingsLoaded = False
        if async_mode:
            self.assetsLoaderThread = AssetsLoaderThread(
                TSHGameAssetManager.instance)
            self.assetsLoaderThread.game = game
            self.assetsLoaderThread.lock = self.assetsLoaderLock
            self.assetsLoaderThread.mods_active = mods_active
            self.assetsLoaderThread.mods_reload_mode = mods_reload_mode
            self.assetsLoaderThread.start(QThread.Priority.HighestPriority)
        else:
            self.assetsLoader = AssetsLoader(
                parent=TSHGameAssetManager.instance
            )
            self.assetsLoader.game = game
            self.assetsLoader.run(mods_active=mods_active, mods_reload_mode=mods_reload_mode)

        # Setup startgg character id to character name
        try:
            sggcharacters = orjson.loads(open('./assets/characters.json', 'rb').read())
        except Exception as e:
            logger.error(f"JSON error in ./assets/characters.json: {e}")
            self.signals.json_error.emit(
                QApplication.translate("app", "Invalid JSON file"),
                f"./assets/characters.json\n\n{e}",
            )
            sggcharacters = {}
        self.startgg_id_to_character = {}

        for c in sggcharacters.get("entities", {}).get("character", []):
            self.startgg_id_to_character[str(c.get("id"))] = c

        # self.programState["asset_path"] = self.selectedGame.get("path")
        # self.programState["game"] = game

        # self.SetupAutocomplete()

        # if self.settings.get("autosave") == True:
        #    self.ExportProgramState()

        # self.gameSelect.clear()

        # self.gameSelect.addItem("")

        # for game in self.games:
        #    self.gameSelect.addItem(self.games[game]["name"])

    def UpdateStageModel(self, mods_active = True):
        # TODO: Make modded content disabled by default
        # TODO: Add checkbox on game bar to enable / disable modded content
        try:
            self.stageModel = QStandardItemModel()
            self.stageModelWithBlank = QStandardItemModel()
            # Add blank
            item = QStandardItem("")
            item.setData({}, Qt.ItemDataRole.UserRole)
            self.stageModelWithBlank.appendRow(item)

            for stage in self.selectedGame.get("stage_to_codename", {}).items():
                # Load stage name translations
                stage[1]["en_name"] = stage[1].get("name")

                # Display name
                display_name = stage[1].get("name")

                locale = TSHLocaleHelper.programLocale
                if locale.replace('-', '_') in stage[1].get("locale", {}):
                    display_name = stage[1].get("locale", {})[
                        locale.replace('-', '_')]
                elif locale.split('-')[0] in stage[1].get("locale", {}):
                    display_name = stage[1].get("locale", {})[
                        locale.split('-')[0]]
                elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale) in stage[1].get("locale", {}):
                    display_name = stage[1].get("locale", {})[
                        TSHLocaleHelper.GetRemaps(TSHLocaleHelper.programLocale)]

                stage[1]["display_name"] = display_name

                # Export name
                export_name = stage[1].get("name")

                locale = TSHLocaleHelper.exportLocale
                if locale.replace('-', '_') in stage[1].get("locale", {}):
                    export_name = stage[1].get("locale", {})[
                        locale.replace('-', '_')]
                elif locale.split('-')[0] in stage[1].get("locale", {}):
                    export_name = stage[1].get("locale", {})[
                        locale.split('-')[0]]
                elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in stage[1].get("locale", {}):
                    export_name = stage[1].get("locale", {})[
                        TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale)]

                stage[1]["name"] = export_name

                item = QStandardItem(f'{stage[1].get("display_name")} / {stage[1].get("en_name")}' if stage[1].get(
                    "display_name") != stage[1].get("en_name") else stage[1].get("display_name"))
                item.setData(stage[1], Qt.ItemDataRole.UserRole)

                item_with_blank = QStandardItem(f'{stage[1].get("display_name")} / {stage[1].get("en_name")}' if stage[1].get(
                    "display_name") != stage[1].get("en_name") else stage[1].get("display_name"))
                item_with_blank.setData(stage[1], Qt.ItemDataRole.UserRole)

                availability = stage[1].get("igdb_playable_list", [])
                igdb_id = self.selectedGame.get("igdb_game_id")
                if stage[1].get("modded"):
                    if not availability or igdb_id in availability:
                        self.has_modded_content = True

                if (not mods_active) and stage[1].get("modded"):
                    item.setEnabled(False)
                    item.setSelectable(False)
                    item_with_blank.setEnabled(False)
                    item_with_blank.setSelectable(False)
                else:
                    if availability and igdb_id not in availability:
                        item.setEnabled(False)
                        item.setSelectable(False)
                        item_with_blank.setEnabled(False)
                        item_with_blank.setSelectable(False)
                    else:
                        self.stageModel.appendRow(item)
                        self.stageModelWithBlank.appendRow(item_with_blank)

                worker = Worker(self.LoadStageImage, *[stage[1], item])
                worker_blank = Worker(self.LoadStageImage, *[stage[1], item_with_blank])
                worker.signals.result.connect(self.LoadStageImageComplete)
                worker_blank.signals.result.connect(self.LoadStageImageComplete)
                self.threadpool.start(worker)
                self.threadpool.start(worker_blank)
            self.stageModelWithBlank.sort(0)
            StateManager.Set("game.stages", {
                v.get("codename"): v
                for v in self.stages.values()
                if v.get("codename")
            })
        except:
            logger.error(traceback.format_exc())

    def LoadStageImage(self, stage, item, progress_callback, cancel_event):
        try:
            if stage.get("path") and os.path.exists(stage.get("path")):
                img = Image.open(stage.get("path"))

                resizeMultiplier = 1

                if img.width > img.height:
                    resizeMultiplier = 64/img.width
                else:
                    resizeMultiplier = 64/img.height

                img = img.resize((int(img.width*resizeMultiplier),
                                 int(img.height*resizeMultiplier)), Image.BILINEAR)

                img = img.convert("RGBA")
                data = img.tobytes("raw", "RGBA")
                qimg = QImage(
                    data, img.size[0], img.size[1], QImage.Format.Format_RGBA8888)
                pix = QPixmap.fromImage(qimg)
                icon = QIcon(pix)

                return ([item, icon])
        except Exception as e:
            img = QPixmap("./assets/icons/cancel.svg").scaled(32, 32)
            icon = QIcon(img)
            logger.error(traceback.format_exc())
            return ([item, icon])

    def LoadStageImageComplete(self, result):
        try:
            if result is not None:
                if result[0] and result[1]:
                    result[0].setIcon(result[1])
        except Exception as e:
            logger.error(traceback.format_exc())
            return (None)

    def UpdateCharacterModel(self, mods_active = True):
        try:
            self.characterModel = QStandardItemModel()

            # Add one empty
            item = QStandardItem("")
            self.characterModel.appendRow(item)

            for c in self.characters.keys():
                item = QStandardItem()
                item.setData(c, Qt.ItemDataRole.EditRole)
                logger.info(c)
                item.setIcon(
                    QIcon(QPixmap.fromImage(QImage(self.stockIcons[c][0]).scaledToWidth(
                        32, Qt.TransformationMode.FastTransformation)))
                )

                data = {
                    "name": self.characters[c].get("export_name"),
                    "en_name": c,
                    "display_name": self.characters[c].get("display_name"),
                    "codename": self.characters[c].get("codename"),
                    "modded": self.characters[c].get("modded", False)
                }

                if self.characters[c].get("display_name") != c:
                    item.setData(
                        f'{self.characters[c].get("display_name")} / {c}', Qt.ItemDataRole.EditRole)

                item.setData(data, Qt.ItemDataRole.UserRole)

                availability = self.characters[c].get("igdb_playable_list", [])
                igdb_id = self.selectedGame.get("igdb_game_id")
                if data.get("modded"):
                    if not availability or igdb_id in availability:
                        self.has_modded_content = True

                if (not mods_active) and data.get("modded"):
                    item.setEnabled(False)
                    item.setSelectable(False)
                else:
                    if availability and igdb_id not in availability:
                        item.setEnabled(False)
                        item.setSelectable(False)
                    else:
                        self.characterModel.appendRow(item)

            self.characterModel.sort(0)
        except:
            logger.error(traceback.format_exc())

    def UpdateColorModel(self):
        try:
            self.colorModel = QStandardItemModel()

            # Add one empty
            item = QStandardItem("")
            self.colorModel.appendRow(item)

            for c in range(len(self.colors)):
                name = self.colors[c].get("name")
                item = QStandardItem()
                item.setData(name, Qt.ItemDataRole.EditRole)
                logger.info(name)

                data = {
                    "name": self.colors[c].get("export_name"),
                    "en_name": c,
                    "display_name": self.colors[c].get("display_name"),
                    "value": self.colors[c].get("value"),
                    "force_opponent": self.colors[c].get("force_opponent")
                }

                icon = QPixmap(100,100)
                icon.fill(QColor("#" + self.colors[c].get("value")))
                item.setIcon(QIcon(icon))


                if self.colors[c].get("display_name") != name:
                    item.setData(
                        f'{self.colors[c].get("display_name")} / {name}', Qt.ItemDataRole.EditRole)

                item.setData(data, Qt.ItemDataRole.UserRole)
                self.colorModel.appendRow(item)

        except:
            logger.error(traceback.format_exc())


    def UpdateVariantModel(self, mods_active=True):
        try:
            self.variantModel = QStandardItemModel()

            # Add one empty
            item = QStandardItem("")
            self.variantModel.appendRow(item)

            for c in self.variants.keys():
                item = QStandardItem()
                item.setData(c, Qt.ItemDataRole.EditRole)
                logger.info(c)

                data = {
                    "name": self.variants[c].get("export_name"),
                    "en_name": c,
                    "display_name": self.variants[c].get("display_name"),
                    "codename": self.variants[c].get("codename"),
                    "modded": self.variants[c].get("modded", False)
                }
                
                data["icon_path"] = self.GetVariantIconPath(data["codename"])
                data["image_size"] = self.GetVariantIconSize(data["codename"])
                if data["icon_path"]:
                    item.setIcon(QIcon(QPixmap.fromImage(QImage(data["icon_path"])))
                    )
                else:
                    item.setIcon(QIcon(QPixmap.fromImage(QImage('./assets/icons/cancel.svg')))
                    )

                if self.variants[c].get("display_name") != c:
                    item.setData(
                        f'{self.variants[c].get("display_name")} / {c}', Qt.ItemDataRole.EditRole)

                availability = self.variants[c].get("igdb_playable_list", [])
                igdb_id = self.selectedGame.get("igdb_game_id")
                if data.get("modded"):
                    if not availability or igdb_id in availability:
                        self.has_modded_content = True

                item.setData(data, Qt.ItemDataRole.UserRole)
                if (not mods_active) and data.get("modded"):
                    item.setEnabled(False)
                    item.setSelectable(False)
                else:
                    if availability and igdb_id not in availability:
                        item.setEnabled(False)
                        item.setSelectable(False)
                    else:
                        self.variantModel.appendRow(item)


            self.variantModel.sort(0)
        except:
            logger.error(traceback.format_exc())

    def GetVariantIconPath(self, variant_codename):
        game_codename = self.selectedGame.get("codename")
        if "__alt_" in game_codename:
            game_codename = game_codename.split("__alt_")[0]
        icon_path, asset_root_path = "", "./user_data/games"
        icon_config_path = f"{asset_root_path}/{game_codename}/variant_icon/config.json"
        if os.path.isfile(icon_config_path):
            with open(icon_config_path, "rt", encoding="utf-8") as icon_config_file:
                try:
                    icon_config = orjson.loads(icon_config_file.read())
                except Exception as e:
                    logger.error(f"JSON error in {icon_config_path}: {e}")
                    self.signals.json_error.emit(
                        QApplication.translate("app", "Invalid JSON file"),
                        f"{icon_config_path}\n\n{e}",
                    )
                    return icon_path
            extensions = ["png", "jpg", "gif", "webp"]
            for extension in extensions:
                icon_filename = f"{asset_root_path}/{game_codename}/variant_icon/{icon_config.get('prefix')}{variant_codename}{icon_config.get('postfix')}.{extension}"
                if os.path.isfile(icon_filename):
                    icon_path = icon_filename
                    break
        return(icon_path)

    def GetVariantIconSize(self, variant_codename):
        game_codename = self.selectedGame.get("codename")
        icon_size, asset_root_path = None, "./user_data/games"
        icon_config_path = f"{asset_root_path}/{game_codename}/variant_icon/config.json"
        if os.path.isfile(icon_config_path):
            with open(icon_config_path, "rt", encoding="utf-8") as icon_config_file:
                try:
                    icon_config = orjson.loads(icon_config_file.read())
                except Exception as e:
                    logger.error(f"JSON error in {icon_config_path}: {e}")
                    self.signals.json_error.emit(
                        QApplication.translate("app", "Invalid JSON file"),
                        f"{icon_config_path}\n\n{e}",
                    )
                    return icon_size
            icon_filename = f"{asset_root_path}/{game_codename}/variant_icon/{icon_config.get('prefix')}{variant_codename}{icon_config.get('postfix')}.png"
            if os.path.isfile(icon_filename):
                icon_size = icon_config.get("image_sizes", {}).get(variant_codename, {}).get("null")
        return(icon_size)

    def UpdateSkinModel(self):
        self.skinModels = {}

        self.workers = []

        for key, character in self.characters.items():
            characterData = character

            if characterData:
                skins = TSHGameAssetManager.instance.skins.get(key, {})

            sortedSkins = [int(k) for k in skins.keys()]
            sortedSkins.sort()

            skinModel = QStandardItemModel()

            allAssetData = []
            allItem = []

            for skin in sortedSkins:
                item = QStandardItem()

                skinModel.appendRow(item)

                assetData = {}
                assetData["assets"] = TSHGameAssetManager.instance.GetCharacterAssets(
                    character.get("codename"), skin)
                if assetData["assets"] == None:
                    assetData["assets"] = {}

                skinIndex = str(skin)

                # Get skin name
                skinNameData = TSHGameAssetManager.instance.characters.get(
                    character.get("en_name"), {}).get("skin_name", {})

                skin_name = character.get("name")
                skin_name_en = character.get("en_name")

                try:
                    locale = TSHLocaleHelper.programLocale

                    if locale.replace("-", "_") in skinNameData.get(skinIndex, {}).get("locale", {}):
                        skin_name = skinNameData.get(skinIndex, {}).get(
                            "locale", {})[locale.replace("-", "_")]
                    elif re.split("-|_", locale)[0] in skinNameData.get(skinIndex, {}).get("locale", {}):
                        skin_name = skinNameData.get(skinIndex, {}).get(
                            "locale", {})[re.split("-|_", locale)[0]]
                    elif TSHLocaleHelper.GetRemaps(TSHLocaleHelper.exportLocale) in skinNameData.get("locale", {}):
                        skin_name = skinNameData.get(skinIndex, {}).get("locale", {})[TSHLocaleHelper.GetRemaps(
                            TSHLocaleHelper.exportLocale)]
                    elif skinNameData.get(skinIndex, {}).get("name"):
                        skin_name = skinNameData.get(skinIndex, {}).get("name")

                    if skinNameData.get(skinIndex, {}).get("name"):
                        skin_name_en = skinNameData.get(
                            skinIndex, {}).get("name")
                except:
                    logger.error(traceback.format_exc())

                if skin_name:
                    assetData["skin_name"] = skin_name if skin_name else skinIndex
                    assetData["en_skin_name"] = skin_name_en if skin_name_en else skinIndex

                if skinNameData.get(skinIndex, {}).get("is_different_character", False):
                    assetData["name"] = skin_name
                    assetData["en_name"] = skin_name_en

                item.setData(skin_name if skin_name else skinIndex,
                             Qt.ItemDataRole.EditRole)
                item.setData(assetData, Qt.ItemDataRole.UserRole)

                allItem.append(item)
                allAssetData.append(assetData)

            worker = Worker(self.LoadSkinImages, *
                            [allAssetData, allItem, skinModel])
            worker.signals.result.connect(self.LoadSkinImagesComplete)
            self.workers.append(worker)

            self.skinModels[key] = skinModel

        for w in self.workers:
            self.threadpool.start(w)

    def LoadSkinImages(self, allAssetData, allItem, skinModel, progress_callback, cancel_event):
        try:
            icons = []

            for i in range(len(allAssetData)):
                assetData = allAssetData[i]

                # Set to use first asset as a fallback
                key = TSHGameAssetManager.instance.biggestCompletePack
                asset = None

                if assetData["assets"].get(key):
                    asset = assetData["assets"][key]
                elif assetData["assets"].get("full"):
                    asset = assetData["assets"]["full"]
                elif assetData["assets"].get("base_files/icon"):
                    asset = assetData["assets"]["base_files/icon"]

                if asset:
                    # pix = QPixmap(asset["asset"])
                    img = Image.open(asset["asset"])
                else:
                    # pix = QPixmap("./assets/icons/cancel.svg").scaled(16,16)
                    img = Image.open("./assets/icons/cancel.svg")

                targetW = 128
                targetH = 96

                originalW = img.width
                originalH = img.height

                proportional_zoom = 1

                if asset.get("average_size"):
                    proportional_zoom = 0
                    proportional_zoom = max(
                        proportional_zoom,
                        (targetW / asset.get("average_size", {}).get("x", 0)) * 1.2
                    )
                    proportional_zoom = max(
                        proportional_zoom,
                        (targetH / asset.get("average_size", {}).get("y", 0)) * 1.2
                    )

                # For cropped assets, zoom to fill
                # Calculate max zoom
                zoom_x = targetW / originalW
                zoom_y = targetH / originalH

                minZoom = 1
                rescalingFactor = 1
                customZoom = 1

                if asset.get("rescaling_factor"):
                    rescalingFactor = asset.get("rescaling_factor")

                uncropped_edge = asset.get("uncropped_edge", [])

                if not uncropped_edge or len(uncropped_edge) == 0:
                    if zoom_x > zoom_y:
                        minZoom = zoom_x
                    else:
                        minZoom = zoom_y
                else:
                    if (
                        "u" in uncropped_edge and
                        "d" in uncropped_edge and
                        "l" in uncropped_edge and
                        "r" in uncropped_edge
                    ):
                        if "icon" in asset.get("type", []):
                            customZoom = 0.5 # Add zoom for icons to fit
                        else:
                            customZoom = 1.2  # Add zoom in for uncropped assets
                        minZoom = customZoom * proportional_zoom * rescalingFactor
                    elif (
                        not "l" in uncropped_edge and
                        not "r" in uncropped_edge
                    ):
                        minZoom = zoom_x
                    elif (
                        not "u" in uncropped_edge and
                        not "d" in uncropped_edge
                    ):
                        minZoom = zoom_y
                    else:
                        minZoom = customZoom * proportional_zoom * rescalingFactor

                zoom = max(minZoom, customZoom * minZoom)

                # Centering
                xx = 0
                yy = 0

                eyesight = asset.get("eyesight")

                if not eyesight:
                    eyesight = {
                        "x": originalW / 2,
                        "y": originalH / 2
                    }

                xx = -eyesight["x"] * zoom + targetW / 2

                maxMoveX = targetW - originalW * zoom

                if not uncropped_edge or not "l" in uncropped_edge:
                    if (xx > 0):
                        xx = 0

                if not uncropped_edge or not "r" in uncropped_edge:
                    if (xx < maxMoveX):
                        xx = maxMoveX

                yy = -eyesight["y"] * zoom + targetH / 2

                maxMoveY = targetH - originalH * zoom

                if not uncropped_edge or not "u" in uncropped_edge:
                    if (yy > 0):
                        yy = 0

                if not uncropped_edge or not "d" in uncropped_edge:
                    if (yy < maxMoveY):
                        yy = maxMoveY

                img = img.resize(
                    (int(originalW*zoom), int(originalH*zoom)), Image.BILINEAR)
                img = img.crop((
                    int(-xx),
                    int(-yy),
                    int(-xx+128),
                    int(-yy+96)
                ))

                img = img.convert("RGBA")
                data = img.tobytes("raw", "RGBA")
                qimg = QImage(
                    data, img.size[0], img.size[1], QImage.Format.Format_RGBA8888)
                pix = QPixmap.fromImage(qimg)
                icon = QIcon(pix)

                icons.append(icon)

            return ([(allItem[i], icons[i]) for i in range(len(allItem))])
        except Exception as e:
            logger.error(traceback.format_exc())
            return (None)

    def LoadSkinImagesComplete(self, results):
        try:
            for result in results:
                if result is not None:
                    if result[0] and result[1]:
                        result[0].setIcon(result[1])
        except Exception as e:
            logger.error(traceback.format_exc())
            return (None)

    def GetCharacterAssets(self, characterCodename: str, skin: int, assetpack: str = None):
        charFiles = {}

        if self.selectedGame is not None:
            assetsPacks = []

            if assetpack:
                assetsPacks = [assetpack]
            else:
                assetsPacks = self.selectedGame.get("assets", {}).items()

            # For each assets pack
            for assetKey, asset in assetsPacks:
                try:
                    # Skip stage icon asset packs
                    if type(asset.get("type")) == list:
                        if "stage_icon" in asset.get("type") or "variant_icon" in asset.get("type"):
                            continue
                    elif type(asset.get("type")) == str:
                        if asset.get("type") in ["stage_icon", "variant_icon"]:
                            continue

                    assetPath = f'{self.selectedGame.get("path")}/{assetKey}/'

                    baseName = asset.get(
                        "prefix", "")+characterCodename+asset.get("postfix", "")
                    pattern = f"({baseName})([0-9]*)\\.([A-Za-z0-9])"

                    skinFiles = _skin_files(assetPath, pattern)

                    if len(skinFiles) > 0:
                        charFiles[assetKey] = {
                            "type": asset.get("type", [])
                        }

                        # If skin exists, load it
                        if skin in skinFiles:
                            charFiles[assetKey]["asset"] = assetPath + \
                                skinFiles[skin]
                        else:
                            # If skin remap exists, load remap
                            if asset.get("skin_mapping", {}).get(characterCodename, {}).get(str(skin)):
                                target = int(asset.get("skin_mapping", {}).get(
                                    characterCodename, {}).get(str(skin)))
                                charFiles[assetKey]["asset"] = assetPath + \
                                    skinFiles[target]
                            # If none is found, default to skin 0
                            else:
                                charFiles[assetKey]["asset"] = assetPath + \
                                    skinFiles[0]

                    if asset.get("eyesights"):
                        eyesights = asset.get("eyesights", {}).get(
                            characterCodename, {})

                        if len(eyesights.keys()) > 0:
                            if str(skin) in eyesights:
                                if assetKey in charFiles:
                                    charFiles[assetKey] = charFiles.get(assetKey, {})
                                    charFiles[assetKey]["eyesight"] = eyesights.get(
                                        str(skin))
                            else:
                                charFiles[assetKey] = charFiles.get(assetKey, {})
                                charFiles[assetKey]["eyesight"] = list(
                                    eyesights.values())[0]
                    
                    if asset.get("image_sizes"):
                        image_sizes = asset.get("image_sizes", {}).get(
                            characterCodename, {})

                        if len(image_sizes.keys()) > 0:
                            if str(skin) in image_sizes:
                                if assetKey in charFiles:
                                    charFiles[assetKey]["image_size"] = image_sizes.get(
                                        str(skin))
                            else:
                                charFiles[assetKey]["image_size"] = list(
                                    image_sizes.values())[0]

                    if asset.get("rescaling_factor"):
                        rescaling_factor = asset.get("rescaling_factor", {}).get(
                            characterCodename, {})

                        if len(rescaling_factor.keys()) > 0:
                            if str(skin) in rescaling_factor:
                                if assetKey in charFiles:
                                    charFiles[assetKey]["rescaling_factor"] = rescaling_factor.get(
                                        str(skin))
                            else:
                                charFiles[assetKey]["rescaling_factor"] = rescaling_factor.get(
                                    "0", 1)

                    if asset.get("unflippable"):
                        unflippable = asset.get("unflippable", {}).get(
                            characterCodename, {})

                        if len(unflippable.keys()) > 0:
                            if str(skin) in unflippable:
                                if assetKey in charFiles:
                                    charFiles[assetKey]["unflippable"] = unflippable.get(
                                        str(skin))
                            else:
                                charFiles[assetKey]["unflippable"] = list(
                                    unflippable.values())[0]

                    if asset.get("metadata"):
                        metadata = {}
                        charFiles[assetKey]['metadata'] = {}
                        for key in range(len(asset.get("metadata"))):
                            metadata[key] = asset.get("metadata", {})[key]["values"].get(
                                characterCodename, {}).get("value", "")
                            charFiles[assetKey]['metadata'][f"{key}"] = {}
                            charFiles[assetKey]['metadata'][f"{key}"]["title_en"] = asset.get("metadata", {})[
                                key].get("title", '')
                            if TSHLocaleHelper.exportLocale in asset.get("metadata", {})[key].get("locale", {}).keys() or TSHLocaleHelper.exportLocale.split('-')[0] in asset.get("metadata", {})[key].get("locale", {}).keys():
                                try:
                                    metadata_title_locale = asset.get("metadata", {})[key].get("locale", {})[
                                        TSHLocaleHelper.exportLocale]
                                except KeyError:
                                    metadata_title_locale = asset.get("metadata", {})[key].get(
                                        "locale", {})[TSHLocaleHelper.exportLocale.split('-')[0]]
                            else:
                                metadata_title_locale = asset.get("metadata", {})[
                                    key].get("title", '')
                            charFiles[assetKey]['metadata'][f"{key}"]["title"] = metadata_title_locale
                            charFiles[assetKey]['metadata'][f"{key}"][f"value_en"] = metadata[key]
                            if TSHLocaleHelper.exportLocale in asset.get("metadata", {})[key]["values"].get(characterCodename, {}).get("locale", {}).keys() or TSHLocaleHelper.exportLocale.split('-')[0] in asset.get("metadata", {})[key]["values"].get(characterCodename, {}).get("locale", {}).keys():
                                try:
                                    metadata[key] = asset.get("metadata", {})[key]["values"].get(
                                        characterCodename, {}).get("locale", {})[TSHLocaleHelper.exportLocale]
                                except KeyError:
                                    metadata[key] = asset.get("metadata", {})[key]["values"].get(
                                        characterCodename, {}).get("locale", {})[TSHLocaleHelper.exportLocale.split('-')[0]]
                            charFiles[assetKey]['metadata'][f"{key}"][f"value"] = metadata[key]

                        # if len(metadata.keys()) > 0:
                        #     if str(skin) in metadata:
                        #         charFiles[assetKey]["metadata"] = metadata.get(
                        #             str(skin))
                        #     else:
                        #         charFiles[assetKey]["metadata"] = list(
                        #             metadata.values())[0]

                    if asset.get("uncropped_edge"):
                        if assetKey in charFiles:
                            charFiles[assetKey]["uncropped_edge"] = asset.get(
                                "uncropped_edge")

                    if asset.get("average_size"):
                        if assetKey in charFiles:
                            charFiles[assetKey]["average_size"] = asset.get(
                                "average_size")
                except Exception as e:
                    logger.error(traceback.format_exc())

        return (charFiles)

    def GetCharacterFromStartGGId(self, smashgg_id: int):
        startggcharacter = self.startgg_id_to_character.get(str(smashgg_id))

        if startggcharacter:
            character = next((c for c in self.characters.items() if c[1].get(
                "smashgg_name") == startggcharacter.get("name")), None)
            if character:
                return character

        return None

    def GetStageFromStartGGId(self, smashgg_id: int):
        stage = next((s for s in self.stages.items() if str(
            s[1].get("smashgg_id")) == str(smashgg_id)), None)
        return stage

    def GetCharacterFromParryGGSlug(self, parrygg_slug: str):
        # parry.gg identifies a character by a URL-friendly slug (e.g.
        # "doctor-mario"); the game asset pack stores that slug on each
        # character as `parrygg_slug`. Mirrors GetCharacterFromStartGGId:
        # returns the (key, character_dict) tuple or None.
        if not parrygg_slug:
            return None
        character = next((c for c in self.characters.items() if c[1].get(
            "parrygg_slug") == parrygg_slug), None)
        if character is None:
            # Distinguish "no character matched this slug" from "no character
            # in this game defines parrygg_slug at all" (i.e. the asset pack
            # predates the parrygg_slug prop) to make tracing easier.
            with_prop = sum(1 for c in self.characters.values() if c.get("parrygg_slug"))
            logger.debug(
                f"GetCharacterFromParryGGSlug: no match for slug '{parrygg_slug}'; "
                f"{with_prop}/{len(self.characters)} characters in the loaded game define 'parrygg_slug'"
            )
        return character


if not os.path.exists("./user_data/games"):
    os.makedirs("./user_data/games")

if TSHGameAssetManager.instance == None:
    TSHGameAssetManager.instance = TSHGameAssetManager()
