/*
 * SPDX-License-Identifier: BSD-2-Clause
 * Copyright (c) 2026, Brettgod1355 <github.com/Brettgod1355>
 * See LICENSE for redistribution conditions and disclaimer.
 */
package gamewatch;

import com.google.gson.GsonBuilder;
import java.awt.Color;
import java.awt.Font;
import java.awt.Graphics2D;
import java.awt.Rectangle;
import java.awt.image.BufferedImage;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Deque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import javax.imageio.ImageIO;
import net.runelite.cache.AreaManager;
import net.runelite.cache.ConfigType;
import net.runelite.cache.IndexType;
import net.runelite.cache.ItemManager;
import net.runelite.cache.MapImageDumper;
import net.runelite.cache.NpcManager;
import net.runelite.cache.ObjectManager;
import net.runelite.cache.WorldMapManager;
import net.runelite.cache.definitions.AreaDefinition;
import net.runelite.cache.definitions.EnumDefinition;
import net.runelite.cache.definitions.ItemDefinition;
import net.runelite.cache.definitions.NpcDefinition;
import net.runelite.cache.definitions.ObjectDefinition;
import net.runelite.cache.definitions.WorldMapElementDefinition;
import net.runelite.cache.definitions.loaders.EnumLoader;
import net.runelite.cache.fs.Archive;
import net.runelite.cache.fs.ArchiveFiles;
import net.runelite.cache.fs.FSFile;
import net.runelite.cache.fs.Index;
import net.runelite.cache.fs.Store;
import net.runelite.cache.region.Location;
import net.runelite.cache.region.Position;
import net.runelite.cache.region.Region;
import net.runelite.cache.region.RegionLoader;

/**
 * Compares two copies of the Old School RuneScape game cache and writes what a map maker wants to know of the
 * difference: monsters, items and objects the newer one adds, map icons and place names that came or went, and
 * every region of the map whose data changed, with a picture of each changed area before and after.
 *
 * <p>Usage: {@code GameWatch <old cache folder> <new cache folder> <output folder> [old label] [new label]}. Writes
 * {@code report.json} and the pictures into the output folder. Reads the caches with RuneLite's cache library.
 */
public final class GameWatch
{
	/** The game's enum of the names of its map icon kinds ("Docking point"), by an icon definition's category. */
	private static final int ICON_KIND_NAMES = 1713;
	private static final int PLANES = 4;
	/** A picture covers at most this many regions each way: 4 is 256 tiles, 1,024 pixels a side. */
	private static final int PICTURE_REGIONS = 4;
	private static final int HEADER = 24;
	private static final int GAP = 16;
	private static final Color OUTLINE = new Color(255, 40, 40);

	private GameWatch()
	{
	}

	/** One cache: what it defines and where it puts it. */
	private static final class Side
	{
		final Store store;
		final String label;
		final Map<Integer, NpcDefinition> npcs = new TreeMap<>();
		final Map<Integer, String> items = new TreeMap<>();
		final Map<Integer, ObjectDefinition> objects = new HashMap<>();
		final Map<Integer, AreaDefinition> areas = new HashMap<>();
		final Map<Integer, String> iconKinds = new HashMap<>();
		final Map<Integer, Region> regions = new TreeMap<>();
		/** Map icons as "kind|x|y|plane" and place names as "name|x|y". */
		final Set<String> icons = new TreeSet<>();
		final Set<String> labels = new TreeSet<>();
		final List<String> errors = new ArrayList<>();
		MapImageDumper dumper;

		Side(Store store, String label)
		{
			this.store = store;
			this.label = label;
		}

		/** Each part on its own: a part RuneLite's library cannot read yet is named, and the rest is still told. */
		void read()
		{
			part("monsters", () ->
			{
				NpcManager manager = new NpcManager(store);
				manager.load();
				for (NpcDefinition npc : manager.getNpcs())
				{
					npcs.put(npc.getId(), npc);
				}
			});
			part("items", () ->
			{
				ItemManager manager = new ItemManager(store);
				manager.load();
				for (ItemDefinition item : manager.getItems())
				{
					if (named(item.getName()))
					{
						items.put(item.id, item.getName());
					}
				}
			});
			part("objects", () ->
			{
				ObjectManager manager = new ObjectManager(store);
				manager.load();
				for (ObjectDefinition object : manager.getObjects())
				{
					objects.put(object.getId(), object);
				}
			});
			part("map icon kinds", () ->
			{
				AreaManager manager = new AreaManager(store);
				manager.load();
				for (AreaDefinition area : manager.getAreas())
				{
					areas.put(area.id, area);
				}
				Archive archive = store.getIndex(IndexType.CONFIGS).getArchive(ConfigType.ENUM.getId());
				ArchiveFiles files = archive.getFiles(store.getStorage().loadArchive(archive));
				FSFile file = files.findFile(ICON_KIND_NAMES);
				if (file != null)
				{
					EnumDefinition names = new EnumLoader().load(ICON_KIND_NAMES, file.getContents());
					for (int i = 0; names.getStringVals() != null && i < names.getKeys().length; i++)
					{
						iconKinds.put(names.getKeys()[i], names.getStringVals()[i]);
					}
				}
			});
			part("map", () ->
			{
				RegionLoader loader = new RegionLoader(store, region -> null);
				dumper = new MapImageDumper(store, loader);
				dumper.setLabelRegions(false);
				dumper.setOutlineRegions(false);
				dumper.load();
				for (Region region : loader.getRegions())
				{
					regions.put(region.getRegionID(), region);
					for (Location at : region.getLocations())
					{
						ObjectDefinition object = objects.get(at.getId());
						if (object != null && object.getMapAreaId() != -1)
						{
							Position p = at.getPosition();
							icons.add(iconKind(object.getMapAreaId()) + "|" + p.getX() + "|" + p.getY() + "|" + p.getZ());
						}
					}
				}
			});
			part("world map", () ->
			{
				WorldMapManager manager = new WorldMapManager(store);
				manager.load();
				for (WorldMapElementDefinition element : manager.getElements())
				{
					AreaDefinition area = areas.get(element.getAreaDefinitionId());
					Position p = element.getWorldPosition();
					if (area == null || p == null)
					{
						continue;
					}
					if (area.spriteId != -1)
					{
						icons.add(iconKind(area.id) + "|" + p.getX() + "|" + p.getY() + "|0");
					}
					else if (named(area.name))
					{
						labels.add(area.name.replace("<br>", " ").trim() + "|" + p.getX() + "|" + p.getY());
					}
				}
			});
		}

		private void part(String name, Part part)
		{
			try
			{
				part.read();
			}
			catch (Exception | LinkageError e)
			{
				errors.add(label + ": could not read the " + name + " (" + e + ")");
			}
		}

		private String iconKind(int areaId)
		{
			AreaDefinition area = areas.get(areaId);
			String kind = area == null ? null : iconKinds.get(area.category);
			if (kind == null && area != null && named(area.name))
			{
				kind = area.name;
			}
			return kind == null ? "Icon " + areaId : kind;
		}

		/**
		 * The checksum of a region's data (its ground and its objects) as the cache's own index holds it; null for a
		 * region this cache does not have. A region is one group of the maps index, numbered as the region is; older
		 * caches named two groups for it ("m50_50", "l50_50"), which are looked for when there is no such group.
		 */
		String checksum(int regionId)
		{
			Index maps = store.getIndex(IndexType.MAPS);
			Archive whole = maps.getArchive(regionId);
			if (whole != null)
			{
				return String.valueOf(whole.getCrc());
			}
			Archive ground = maps.findArchiveByName("m" + (regionId >> 8) + "_" + (regionId & 0xFF));
			Archive placed = maps.findArchiveByName("l" + (regionId >> 8) + "_" + (regionId & 0xFF));
			return ground == null && placed == null ? null
				: (ground == null ? "-" : ground.getCrc()) + "/" + (placed == null ? "-" : placed.getCrc());
		}

		BufferedImage draw(int regionId, int plane, int size)
		{
			Region region = regions.get(regionId);
			if (region != null && dumper != null)
			{
				try
				{
					return dumper.drawRegion(region, plane);
				}
				catch (RuntimeException e)
				{
					errors.add(label + ": could not draw region " + regionId + " (" + e + ")");
				}
			}
			BufferedImage none = new BufferedImage(size, size, BufferedImage.TYPE_INT_RGB);
			Graphics2D g = none.createGraphics();
			g.setColor(new Color(24, 24, 24));
			g.fillRect(0, 0, size, size);
			g.dispose();
			return none;
		}
	}

	private interface Part
	{
		void read() throws Exception;
	}

	private static boolean named(String name)
	{
		return name != null && !name.isEmpty() && !name.equalsIgnoreCase("null");
	}

	public static void main(String[] args) throws Exception
	{
		if (args.length < 3)
		{
			System.err.println("usage: GameWatch <old cache> <new cache> <output folder> [old label] [new label]");
			System.exit(2);
		}
		System.setProperty("java.awt.headless", "true");
		File out = new File(args[2]);
		Files.createDirectories(out.toPath());
		try (Store oldStore = new Store(new File(args[0])); Store newStore = new Store(new File(args[1])))
		{
			oldStore.load();
			newStore.load();
			Side before = new Side(oldStore, args.length > 3 ? args[3] : "before");
			Side after = new Side(newStore, args.length > 4 ? args[4] : "after");
			before.read();
			after.read();

			Map<String, Object> report = new LinkedHashMap<>();
			report.put("before", before.label);
			report.put("after", after.label);
			monsters(before, after, report);
			named("items", before.items, after.items, report);
			Map<Integer, String> oldObjects = new TreeMap<>();
			Map<Integer, String> newObjects = new TreeMap<>();
			before.objects.forEach((id, o) -> oldObjects.put(id, named(o.getName()) ? o.getName() : ""));
			after.objects.forEach((id, o) -> newObjects.put(id, named(o.getName()) ? o.getName() : ""));
			named("objects", oldObjects, newObjects, report);
			report.put("icons_added", places(after.icons, before.icons, true));
			report.put("icons_removed", places(before.icons, after.icons, true));
			report.put("labels_added", places(after.labels, before.labels, false));
			report.put("labels_removed", places(before.labels, after.labels, false));
			List<Map<String, Object>> regions = regions(before, after);
			report.put("regions", regions);
			report.put("pictures", pictures(before, after, regions, out));
			List<String> errors = new ArrayList<>(before.errors);
			errors.addAll(after.errors);
			report.put("errors", errors);
			Files.write(new File(out, "report.json").toPath(),
				new GsonBuilder().setPrettyPrinting().disableHtmlEscaping().create().toJson(report)
					.getBytes(StandardCharsets.UTF_8));
			System.err.println("regions changed: " + regions.size() + ", errors: " + errors.size());
		}
	}

	/** New monsters and other new NPCs, one row a name and level with its ids; and those whose name or level changed. */
	private static void monsters(Side before, Side after, Map<String, Object> report)
	{
		Map<String, Map<String, Object>> added = new LinkedHashMap<>();
		List<Map<String, Object>> changed = new ArrayList<>();
		for (NpcDefinition npc : after.npcs.values())
		{
			NpcDefinition was = before.npcs.get(npc.getId());
			if (was == null && named(npc.getName()))
			{
				Map<String, Object> row = added.computeIfAbsent(npc.getName() + "|" + npc.combatLevel, k ->
				{
					Map<String, Object> made = new LinkedHashMap<>();
					made.put("name", npc.getName());
					made.put("level", npc.combatLevel);
					made.put("ids", new ArrayList<Integer>());
					return made;
				});
				ids(row).add(npc.getId());
			}
			else if (was != null && named(npc.getName())
				&& (!Objects.equals(was.getName(), npc.getName()) || was.combatLevel != npc.combatLevel))
			{
				Map<String, Object> row = new LinkedHashMap<>();
				row.put("id", npc.getId());
				row.put("was", was.getName() + " (level " + was.combatLevel + ")");
				row.put("name", npc.getName());
				row.put("level", npc.combatLevel);
				changed.add(row);
			}
		}
		report.put("npcs_added", new ArrayList<>(added.values()));
		report.put("npcs_changed", changed);
		report.put("npcs_removed", count(before.npcs.keySet(), after.npcs.keySet()));
	}

	@SuppressWarnings("unchecked")
	private static List<Integer> ids(Map<String, Object> row)
	{
		return (List<Integer>) row.get("ids");
	}

	/** The named things of one kind the new cache adds, one row a name with its ids, and how many went. */
	private static void named(String kind, Map<Integer, String> before, Map<Integer, String> after,
		Map<String, Object> report)
	{
		Map<String, Map<String, Object>> added = new LinkedHashMap<>();
		List<Map<String, Object>> renamed = new ArrayList<>();
		for (Map.Entry<Integer, String> entry : after.entrySet())
		{
			String name = entry.getValue();
			String was = before.get(entry.getKey());
			if (was == null && !name.isEmpty())
			{
				Map<String, Object> row = added.computeIfAbsent(name, k ->
				{
					Map<String, Object> made = new LinkedHashMap<>();
					made.put("name", name);
					made.put("ids", new ArrayList<Integer>());
					return made;
				});
				ids(row).add(entry.getKey());
			}
			else if (was != null && !was.equals(name) && !name.isEmpty())
			{
				Map<String, Object> row = new LinkedHashMap<>();
				row.put("id", entry.getKey());
				row.put("was", was);
				row.put("name", name);
				renamed.add(row);
			}
		}
		report.put(kind + "_added", new ArrayList<>(added.values()));
		report.put(kind + "_renamed", renamed);
		report.put(kind + "_removed", count(before.keySet(), after.keySet()));
	}

	private static int count(Set<Integer> in, Set<Integer> notIn)
	{
		int n = 0;
		for (int id : in)
		{
			if (!notIn.contains(id))
			{
				n++;
			}
		}
		return n;
	}

	/** The icons or place names in one set and not the other, each with its tile. */
	private static List<Map<String, Object>> places(Set<String> in, Set<String> notIn, boolean plane)
	{
		List<Map<String, Object>> out = new ArrayList<>();
		for (String key : in)
		{
			if (notIn.contains(key))
			{
				continue;
			}
			String[] f = key.split("\\|");
			Map<String, Object> row = new LinkedHashMap<>();
			row.put("name", f[0]);
			row.put("x", Integer.parseInt(f[1]));
			row.put("y", Integer.parseInt(f[2]));
			if (plane)
			{
				row.put("plane", Integer.parseInt(f[3]));
			}
			out.add(row);
		}
		return out;
	}

	/** Every region whose ground or objects differ between the caches, with what differs. */
	private static List<Map<String, Object>> regions(Side before, Side after)
	{
		Set<Integer> all = new TreeSet<>(before.regions.keySet());
		all.addAll(after.regions.keySet());
		List<Map<String, Object>> out = new ArrayList<>();
		for (int id : all)
		{
			String was = before.checksum(id);
			String now = after.checksum(id);
			if (Objects.equals(was, now))
			{
				continue;
			}
			Region old = before.regions.get(id);
			Region fresh = after.regions.get(id);
			Map<String, Object> row = new LinkedHashMap<>();
			row.put("id", id);
			row.put("x", (id >> 8) * 64);
			row.put("y", (id & 0xFF) * 64);
			row.put("change", old == null ? "new" : fresh == null ? "removed" : "changed");
			Set<String> oldPlaced = placed(old);
			Set<String> newPlaced = placed(fresh);
			Map<String, Integer> addedNames = new TreeMap<>();
			Map<String, Integer> removedNames = new TreeMap<>();
			Set<Integer> planes = new TreeSet<>();
			int added = tally(newPlaced, oldPlaced, after, addedNames, planes);
			int removed = tally(oldPlaced, newPlaced, before, removedNames, planes);
			row.put("objects_added", added);
			row.put("objects_removed", removed);
			row.put("added_names", addedNames);
			row.put("removed_names", removedNames);
			int tiles = 0;
			for (int z = 0; old != null && fresh != null && z < PLANES; z++)
			{
				for (int x = 0; x < Region.X; x++)
				{
					for (int y = 0; y < Region.Y; y++)
					{
						if (old.getTileHeight(z, x, y) != fresh.getTileHeight(z, x, y)
							|| old.getTileSetting(z, x, y) != fresh.getTileSetting(z, x, y)
							|| old.getOverlayId(z, x, y) != fresh.getOverlayId(z, x, y)
							|| old.getOverlayPath(z, x, y) != fresh.getOverlayPath(z, x, y)
							|| old.getOverlayRotation(z, x, y) != fresh.getOverlayRotation(z, x, y)
							|| old.getUnderlayId(z, x, y) != fresh.getUnderlayId(z, x, y))
						{
							tiles++;
							planes.add(z);
						}
					}
				}
			}
			row.put("tiles_changed", tiles);
			row.put("planes", new ArrayList<>(planes));
			out.add(row);
		}
		return out;
	}

	private static Set<String> placed(Region region)
	{
		Set<String> out = new HashSet<>();
		if (region != null)
		{
			for (Location at : region.getLocations())
			{
				Position p = at.getPosition();
				out.add(at.getId() + "|" + at.getType() + "|" + at.getOrientation() + "|" + p.getX() + "|" + p.getY() + "|"
					+ p.getZ());
			}
		}
		return out;
	}

	private static int tally(Set<String> in, Set<String> notIn, Side side, Map<String, Integer> names, Set<Integer> planes)
	{
		int n = 0;
		for (String key : in)
		{
			if (notIn.contains(key))
			{
				continue;
			}
			n++;
			String[] f = key.split("\\|");
			planes.add(Integer.parseInt(f[5]));
			ObjectDefinition object = side.objects.get(Integer.parseInt(f[0]));
			if (object != null && named(object.getName()))
			{
				names.merge(object.getName(), 1, Integer::sum);
			}
		}
		return n;
	}

	/**
	 * One picture for each group of changed regions that touch (cut into squares of {@link #PICTURE_REGIONS}): the
	 * area before on the left, after on the right, on the lowest floor that looks different, with a red frame round
	 * what differs in each region. A group that looks the same on every floor gets no picture and says so.
	 */
	private static List<Map<String, Object>> pictures(Side before, Side after, List<Map<String, Object>> regions, File out)
		throws IOException
	{
		Set<Integer> changed = new TreeSet<>();
		for (Map<String, Object> row : regions)
		{
			changed.add((Integer) row.get("id"));
		}
		List<Map<String, Object>> pictures = new ArrayList<>();
		Set<Integer> seen = new HashSet<>();
		int number = 0;
		for (int start : changed)
		{
			if (!seen.add(start))
			{
				continue;
			}
			Set<Integer> group = new TreeSet<>();
			Deque<Integer> queue = new ArrayDeque<>(Collections.singleton(start));
			while (!queue.isEmpty())
			{
				int id = queue.poll();
				group.add(id);
				for (int dx = -1; dx <= 1; dx++)
				{
					for (int dy = -1; dy <= 1; dy++)
					{
						int near = (id >> 8) + dx << 8 | (id & 0xFF) + dy;
						if (changed.contains(near) && seen.add(near))
						{
							queue.add(near);
						}
					}
				}
			}
			int minX = Integer.MAX_VALUE;
			int minY = Integer.MAX_VALUE;
			int maxX = 0;
			int maxY = 0;
			for (int id : group)
			{
				minX = Math.min(minX, id >> 8);
				maxX = Math.max(maxX, id >> 8);
				minY = Math.min(minY, id & 0xFF);
				maxY = Math.max(maxY, id & 0xFF);
			}
			for (int x0 = minX; x0 <= maxX; x0 += PICTURE_REGIONS)
			{
				for (int y0 = minY; y0 <= maxY; y0 += PICTURE_REGIONS)
				{
					List<Integer> part = new ArrayList<>();
					int x1 = x0;
					int y1 = y0;
					int px0 = Integer.MAX_VALUE;
					int py0 = Integer.MAX_VALUE;
					for (int id : group)
					{
						int x = id >> 8;
						int y = id & 0xFF;
						if (x >= x0 && x < x0 + PICTURE_REGIONS && y >= y0 && y < y0 + PICTURE_REGIONS)
						{
							part.add(id);
							px0 = Math.min(px0, x);
							py0 = Math.min(py0, y);
							x1 = Math.max(x1, x);
							y1 = Math.max(y1, y);
						}
					}
					if (part.isEmpty())
					{
						continue;
					}
					number++;
					Map<String, Object> row = new LinkedHashMap<>();
					row.put("number", number);
					row.put("regions", part);
					row.put("x0", px0 * 64);
					row.put("y0", py0 * 64);
					row.put("x1", x1 * 64 + 63);
					row.put("y1", y1 * 64 + 63);
					String file = draw(before, after, part, px0, py0, x1, y1, row, out, number);
					row.put("file", file);
					pictures.add(row);
				}
			}
		}
		return pictures;
	}

	private static String draw(Side before, Side after, List<Integer> part, int x0, int y0, int x1, int y1,
		Map<String, Object> row, File out, int number) throws IOException
	{
		int size = 0;
		for (int plane = 0; plane < PLANES; plane++)
		{
			Map<Integer, BufferedImage> olds = new HashMap<>();
			Map<Integer, BufferedImage> news = new HashMap<>();
			Map<Integer, Rectangle> frames = new HashMap<>();
			long differing = 0;
			for (int x = x0; x <= x1; x++)
			{
				for (int y = y0; y <= y1; y++)
				{
					int id = x << 8 | y;
					if (size == 0)
					{
						Region any = after.regions.containsKey(id) ? after.regions.get(id) : before.regions.get(id);
						size = any == null || after.dumper == null ? 256 : after.dumper.drawRegion(any, 0).getWidth();
					}
					BufferedImage was = before.draw(id, plane, size);
					BufferedImage now = after.draw(id, plane, size);
					olds.put(id, was);
					news.put(id, now);
					if (!part.contains(id))
					{
						continue;
					}
					int left = size;
					int top = size;
					int right = -1;
					int bottom = -1;
					for (int px = 0; px < size; px++)
					{
						for (int py = 0; py < size; py++)
						{
							if (was.getRGB(px, py) != now.getRGB(px, py))
							{
								differing++;
								left = Math.min(left, px);
								right = Math.max(right, px);
								top = Math.min(top, py);
								bottom = Math.max(bottom, py);
							}
						}
					}
					if (right >= 0)
					{
						frames.put(id, new Rectangle(left, top, right - left + 1, bottom - top + 1));
					}
				}
			}
			if (differing == 0)
			{
				continue;
			}
			int width = (x1 - x0 + 1) * size;
			int height = (y1 - y0 + 1) * size;
			BufferedImage picture = new BufferedImage(width * 2 + GAP, height + HEADER, BufferedImage.TYPE_INT_RGB);
			Graphics2D g = picture.createGraphics();
			g.setColor(new Color(20, 20, 24));
			g.fillRect(0, 0, picture.getWidth(), picture.getHeight());
			for (int x = x0; x <= x1; x++)
			{
				for (int y = y0; y <= y1; y++)
				{
					int id = x << 8 | y;
					int px = (x - x0) * size;
					// north is up: the highest region row is the picture's first
					int py = HEADER + (y1 - y) * size;
					g.drawImage(olds.get(id), px, py, null);
					g.drawImage(news.get(id), width + GAP + px, py, null);
					Rectangle frame = frames.get(id);
					// a frame round what differs, kept inside its region; none where most of the region differs
					if (frame != null && (frame.width < size * 3 / 4 || frame.height < size * 3 / 4))
					{
						int left = Math.max(0, frame.x - 3);
						int top = Math.max(0, frame.y - 3);
						int right = Math.min(size - 1, frame.x + frame.width + 2);
						int bottom = Math.min(size - 1, frame.y + frame.height + 2);
						g.setColor(OUTLINE);
						for (int side = 0; side < 2; side++)
						{
							g.drawRect(side * (width + GAP) + px + left, py + top, right - left, bottom - top);
						}
					}
				}
			}
			g.setColor(Color.WHITE);
			g.setFont(new Font(Font.SANS_SERIF, Font.BOLD, 13));
			String floor = plane == 0 ? "" : ", floor " + plane;
			g.drawString("Before: " + before.label + floor, 6, 17);
			g.drawString("After: " + after.label + floor, width + GAP + 6, 17);
			g.dispose();
			String file = String.format("area-%02d.png", number);
			ImageIO.write(picture, "png", new File(out, file));
			row.put("plane", plane);
			row.put("pixels_changed", differing);
			return file;
		}
		row.put("plane", -1);
		row.put("pixels_changed", 0);
		return null;
	}
}
