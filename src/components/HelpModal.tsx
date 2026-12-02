import React, { useState, useEffect, useRef } from 'react';
import { useModalFocus } from '../hooks/useModalFocus';
import { 
  X, 
  Check, 
  Sparkles, 
  Keyboard, 
  LayoutDashboard, 
  Gamepad2, 
  Monitor,
  Gift, 
  SlidersHorizontal,
  Zap,
  ShieldCheck,
  Radio,
  Coins,
  RefreshCw,
  FolderSync,
  Clock,
  KeyRound,
  Store,
  Layers,
  CircleHelp,
  Lightbulb,
  Timer,
  Award,
  ScrollText,
  PauseCircle,
  Bell,
  CopyCheck,
  HardDriveDownload,
  ListChecks,
  BookOpen,
  ExternalLink
} from 'lucide-react';
import { NavTab } from '../types';
import { useTactileAudio } from '../hooks/useTactileAudio';
import { getLang } from '../i18n';

const GUIDE_URL = {
  ru: 'https://github.com/MortuisVMain/Hell-Harvest/blob/main/docs/%D0%98%D0%9D%D0%A1%D0%A2%D0%A0%D0%A3%D0%9A%D0%A6%D0%98%D0%AF.md',
  en: 'https://github.com/MortuisVMain/Hell-Harvest/blob/main/docs/GUIDE.md',
};

interface HelpModalProps {
  isOpen: boolean;
  onClose: () => void;
  activeTab?: NavTab;
  /** False while the Dimmer tab is turned off in Settings: its hotkeys do nothing, so their rows are hidden. */
  dimmerEnabled?: boolean;
  /** The digits that open tabs right now ('1–6'): they follow the visible tabs, so the label does too. */
  digitRange?: string;
}

type HelpCategory = 'dashboard' | 'shelf' | 'giveaways' | 'steamidle' | 'dimmer' | 'settings' | 'hotkeys';

interface TipItem {
  icon: React.ReactNode;
  title: string;
  description: string;
  badge?: string;
}

const TAB_TIPS: Record<Exclude<HelpCategory, 'hotkeys'>, { label: string; icon: React.ReactNode; title: string; tips: TipItem[] }> = {
  dashboard: {
    label: 'Дашборд',
    icon: <LayoutDashboard size={15} aria-hidden="true" focusable="false" />,
    title: 'Советы по дашборду и фарму',
    tips: [
      {
        icon: <Zap size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Фарм без видео',
        description: 'Hell Harvest общается с серверами Twitch напрямую, не скачивая видеопоток. Видеокарта не нагружается, а трафик экономится: до 2,5 ГБ в час.',
        badge: '0% GPU'
      },
      {
        icon: <Radio size={16} className="text-emerald-400" aria-hidden="true" focusable="false" />,
        title: 'Замена зависшего стрима',
        description: 'Если стример закончил эфир, выключил дропы или минуты перестали идти, Hell Harvest сам перейдёт на другого стримера. Включается в Настройках: «Менять зависший стрим».',
        badge: 'Автозамена'
      },
      {
        icon: <Sparkles size={16} className="text-amber-400" aria-hidden="true" focusable="false" />,
        title: 'Принудительный фокус на игре',
        description: 'Хотите забрать дроп конкретной игры вне очереди? Используйте выпадающий список «Выбрать игру для фарма» в блоке ручного фокуса. После завершения сбора Hell Harvest сам вернется к обычной очереди.',
        badge: 'Вне очереди'
      },
      {
        icon: <Coins size={16} className="text-amber-300" aria-hidden="true" focusable="false" />,
        title: 'Бонусные баллы канала',
        description: 'Hell Harvest сам нажимает на сундуки с баллами на стримах (+50 за каждый), и вкладку браузера держать открытой не нужно. Включается в Настройках: «Собирать бонусные баллы канала».',
        badge: '+50 очков'
      }
    ]
  },
  shelf: {
    label: 'Полка игр',
    icon: <Gamepad2 size={15} aria-hidden="true" focusable="false" />,
    title: 'Советы по управлению библиотекой и очередью',
    tips: [
      {
        icon: <Layers size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Очередь по порядку (#1, #2, #3)',
        description: 'Hell Harvest фармит игры из очереди строго сверху вниз. Порядок меняется стрелками на карточке игры. Вкладка «Активные кампании» показывает только то, что идёт прямо сейчас, новые кампании с меткой «НОВАЯ» стоят первыми.',
        badge: 'Порядок'
      },
      {
        icon: <FolderSync size={16} className="text-sky-400" aria-hidden="true" focusable="false" />,
        title: 'Автопоиск установленных игр на ПК',
        description: 'Сканер проверяет библиотеки Steam, Epic Games, GOG и пользовательские папки. Игры, найденные на вашем компьютере, автоматически отмечаются значком «Установлено на ПК».',
        badge: 'Авто-сканер'
      },
      {
        icon: <ShieldCheck size={16} className="text-rose-400" aria-hidden="true" focusable="false" />,
        title: 'Исключения и скрытие лишних игр',
        description: 'Не хотите фармить игру — нажмите «Исключить» на карточке. Она уйдёт в список «Исключения»; он и список «Удалённые» открываются в меню справа от поиска.',
        badge: 'Исключения'
      },
      {
        icon: <Gift size={16} className="text-lime-400" aria-hidden="true" focusable="false" />,
        title: 'Вкладка «Собрано» и журнал Trophies.md',
        description: 'Полученные награды попадают во вкладку «Собрано» с точным временем и записываются в файл Trophies.md рядом с программой. Блок «Трофеи» на других вкладках свёрнут в одну строку.',
        badge: 'Трофеи'
      }
    ]
  },
  giveaways: {
    label: 'Раздачи',
    icon: <Gift size={15} aria-hidden="true" focusable="false" />,
    title: 'Советы по бесплатным раздачам',
    tips: [
      {
        icon: <KeyRound size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Вход в магазины в один клик',
        description: 'Нажмите «Войти» на карточке магазина. Откроется окно браузера: войдите один раз, и сессия сохранится. Сменить аккаунт можно кнопкой на карточке.',
        badge: 'Один раз'
      },
      {
        icon: <Clock size={16} className="text-cyan-400" aria-hidden="true" focusable="false" />,
        title: 'Быстрая проверка перед запуском',
        description: 'Перед тяжёлым браузером для GOG и Steam сборщик быстро смотрит витрины. Если бесплатных игр сейчас нет, шаг завершается сразу и ПК не нагружается.',
        badge: 'Быстро'
      },
      {
        icon: <Store size={16} className="text-purple-400" aria-hidden="true" focusable="false" />,
        title: 'Бесплатные ассеты Fab и Unity Store',
        description: 'Помимо классических игр Epic Games Store, Hell Harvest автоматически забирает временные бесплатные паки для Unreal Engine (Fab) и Unity Asset Store прямо на ваш аккаунт разработчика.',
        badge: 'UE & Unity'
      },
      {
        icon: <ShieldCheck size={16} className="text-emerald-400" aria-hidden="true" focusable="false" />,
        title: 'Фоновый режим',
        description: 'Кнопка «Фоновый режим» скрывает окно браузера: сборщик работает тихо и не перехватывает мышь и клавиатуру, можно спокойно работать или играть.',
        badge: 'Без окна'
      },
      {
        icon: <ListChecks size={16} className="text-sky-400" aria-hidden="true" focusable="false" />,
        title: 'Что нужно для раздач',
        description: 'Кнопка «Проверить готовность» показывает, чего не хватает: Node.js 20 или новее, браузерный движок, входы в магазины, автосбор по расписанию. Движок скачивается сам при первом запуске.',
        badge: 'Проверка'
      }
    ]
  },
  steamidle: {
    label: 'Steam IDLE',
    icon: <Layers size={15} aria-hidden="true" focusable="false" />,
    title: 'Советы по Steam IDLE',
    tips: [
      {
        icon: <Layers size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Фарм карточек Steam',
        description: 'Нужны запущенный клиент Steam, вход на сайте Steam и подтверждённый риск. Игры идут по одной: Hell Harvest держит игру, пока выпадают карточки, потом берёт следующую. Видно, сколько карточек осталось, примерное время и сколько выпало сегодня. Это противоречит правилам Steam об автоматических наградах, риск на вашей стороне.',
        badge: 'Карточки'
      },
      {
        icon: <Timer size={16} className="text-cyan-400" aria-hidden="true" focusable="false" />,
        title: 'Часы для ограниченных аккаунтов',
        description: 'Новые аккаунты и аккаунты после возвратов не получают карточек, пока в игре нет нескольких часов. Пока часов мало, игры идут вместе (до 32), потом по одной. Порог задаётся полем «Часов до первой карточки», по умолчанию 3. Подсказка предложит подходящее значение, 0 выключает эту фазу.',
        badge: 'Порог часов'
      },
      {
        icon: <Award size={16} className="text-amber-400" aria-hidden="true" focusable="false" />,
        title: 'Достижения',
        description: 'Включаются отдельно и необратимы: выданное достижение приложение не снимет. В играх с античитом выдача запрещена, список можно дополнить своими играми. Начните с одной одиночной игры. Пауза между выдачами случайная.',
        badge: 'Осторожно'
      },
      {
        icon: <ScrollText size={16} className="text-sky-400" aria-hidden="true" focusable="false" />,
        title: 'Журнал для отчёта об ошибке',
        description: 'Панель «Журнал» показывает, что делает модуль: игры, карточки, часы, ошибки. «Копировать» берёт всё сразу. Steam ID и пути в нём замазаны, так что его можно приложить к сообщению о проблеме.',
        badge: 'Копировать'
      },
      {
        icon: <PauseCircle size={16} className="text-violet-400" aria-hidden="true" focusable="false" />,
        title: 'Пауза, пока вы играете',
        description: 'Вы запустили свою игру, и фарм отпускает свои. Он продолжится сам через пару минут после того, как вы её закроете. Выключается переключателем «Ставить фарм на паузу, пока вы играете».',
        badge: 'Само'
      },
      {
        icon: <Bell size={16} className="text-emerald-400" aria-hidden="true" focusable="false" />,
        title: 'Уведомления о фарме',
        description: 'Все карточки собраны, фарм остановился из-за ошибки, фаза часов отключена и дневная сводка. Приходят и в Telegram или Discord, если они подключены в Настройках.',
        badge: 'События'
      }
    ]
  },
  dimmer: {
    label: 'Диммер',
    icon: <Monitor size={15} aria-hidden="true" focusable="false" />,
    title: 'Управление яркостью и экранами',
    tips: [
      {
        icon: <SlidersHorizontal size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Одна карточка на монитор',
        description: 'У каждого монитора свой ползунок, своя база и кнопка «Затемнить этот». Если монитор не принимает команды яркости, доступно только программное затемнение.',
        badge: 'По мониторам'
      },
      {
        icon: <ShieldCheck size={16} className="text-violet-400" aria-hidden="true" focusable="false" />,
        title: 'База яркости',
        description: 'Нажмите «Запомнить как базу», а потом меняйте яркость как угодно: «Вернуть к базе» (или Alt+Shift+Backspace) вернёт сохранённый уровень, даже из игры.',
        badge: 'Возврат'
      }
    ]
  },
  settings: {
    label: 'Настройки',
    icon: <SlidersHorizontal size={15} aria-hidden="true" focusable="false" />,
    title: 'Советы по настройкам и защите ПК',
    tips: [
      {
        icon: <ShieldCheck size={16} className="text-violet-400" aria-hidden="true" focusable="false" />,
        title: 'Пауза, когда вы играете',
        description: 'Как только Hell Harvest замечает запущенную игру, он ставит фарм на паузу и не отнимает ресурсы у видеокарты и процессора. Закрыли игру — фарм продолжится.',
        badge: 'Больше FPS'
      },
      {
        icon: <Clock size={16} className="text-amber-400" aria-hidden="true" focusable="false" />,
        title: 'Выключить или усыпить ПК после очереди',
        description: 'Когда все дропы очереди получены, Hell Harvest за 60 секунд предупредит и выполнит выбранное действие: сон, выключение или блокировка. Кнопка «Проверить таймер» только показывает отсчёт, ПК не трогает.',
        badge: 'После очереди'
      },
      {
        icon: <RefreshCw size={16} className="text-(--led-mint)" aria-hidden="true" focusable="false" />,
        title: 'Автообновление в 1 клик через GitHub',
        description: 'Hell Harvest проверяет релизы на GitHub. Когда выходит новая версия, её можно поставить прямо из приложения: вход, настройки и журнал сохранятся.',
        badge: 'Данные целы'
      },
      {
        icon: <Lightbulb size={16} className="text-blue-400" aria-hidden="true" focusable="false" />,
        title: 'Диагностический отчет для поддержки',
        description: 'Если что-то работает не так, кнопка «Отчет» внизу Настроек соберёт техническую сводку без паролей и токенов — её можно отправить на разбор.',
        badge: 'Без секретов'
      },
      {
        icon: <Clock size={16} className="text-cyan-400" aria-hidden="true" focusable="false" />,
        title: 'Фарм по расписанию',
        description: 'Выберите дни недели и часы: вне окна фарм стоит на паузе. Окно может переходить через полночь. На дашборде кнопка «Выключить расписание и фармить сейчас» снимает ограничение.',
        badge: 'Окно фарма'
      },
      {
        icon: <Bell size={16} className="text-emerald-400" aria-hidden="true" focusable="false" />,
        title: 'Уведомления в Telegram и Discord',
        description: 'Те же события, что и всплывающие окна Windows, можно получать в мессенджере: нужен токен бота Telegram или адрес вебхука Discord. Они хранятся зашифрованными только на этом ПК.',
        badge: 'Мессенджеры'
      },
      {
        icon: <CopyCheck size={16} className="text-amber-400" aria-hidden="true" focusable="false" />,
        title: 'Другие копии в автозапуске',
        description: 'Блок в Настройках находит старые папки программы, которые стартуют вместе с Windows. Запись можно убрать (оригинал сохраняется), запущенную копию закрыть, а автозапуск перенести на эту. Установщик обновляет программу на месте и копий не плодит.',
        badge: 'Без дублей'
      },
      {
        icon: <HardDriveDownload size={16} className="text-sky-400" aria-hidden="true" focusable="false" />,
        title: 'Перенос данных и бэкап',
        description: 'Кнопка «Перенести данные из этой копии» забирает настройки, вход и трофеи из старой копии. «Бэкап профиля (.zip)» и «Восстановить из бэкапа» сохраняют и возвращают профиль целиком.',
        badge: 'Данные'
      }
    ]
  }
};

type HotkeyRow = { key: string; label: string; desc: string; dimmerOnly?: boolean; descWithoutDimmer?: string; digits?: boolean };

const HOTKEYS_LIST: HotkeyRow[] = [
  { key: 'Цифры', label: 'Переключение вкладок', desc: 'Цифра открывает вкладку по порядку слева направо; выключенные вкладки пропускаются', digits: true },
  { key: 'Ctrl + K', label: 'Палитра команд', desc: 'Открывает быстрый переход и поиск по играм' },
  { key: 'Ctrl + M', label: 'Режим PiP', desc: 'Переключает компактный режим окна' },
  { key: 'Ctrl + Shift + H', label: 'Центр проверки', desc: 'Открывает проверку работы, отчёты и логи' },
  { key: 'Alt + Backspace', label: 'Сброс ручного фокуса', desc: 'Возвращает фарм из выбранной вручную игры к обычной очереди. На вкладке «Диммер» — блэкаут экранов', descWithoutDimmer: 'Возвращает фарм из выбранной вручную игры к обычной очереди' },
  { key: 'Alt + Shift + Backspace', label: 'Восстановить яркость', desc: 'Возвращает сохраненную базовую яркость дисплеев', dimmerOnly: true },
  { key: 'F5', label: 'Обновить данные', desc: 'Заново запрашивает кампании у Twitch' },
  { key: 'Esc', label: 'Закрыть модальное окно', desc: 'Мгновенное закрытие справки, каталога или окна обновления. На вкладке «Диммер» — выход из блэкаута', descWithoutDimmer: 'Мгновенное закрытие справки, каталога или окна обновления' },
  { key: 'Колесо мыши над диском', label: 'Общая яркость', desc: 'На вкладке «Диммер»: каждый щелчок колеса меняет общую яркость на 5 %', dimmerOnly: true },
  { key: 'Клик по иконке трея', label: 'Свернуть / Развернуть', desc: 'Прячет Hell Harvest в системный трей Windows для тихой работы в фоне' },
  { key: 'Двойной клик по шапке', label: 'Оконный режим', desc: 'Переключение между полноэкранным и стандартным размером окна' },
  { key: 'Колесо мыши', label: 'Лог консоли', desc: 'Скролл ленты реального времени в терминале активности' },
];

export const HelpModal: React.FC<HelpModalProps> = ({ isOpen, onClose, activeTab = 'dashboard', dimmerEnabled = true, digitRange = '' }) => {
  const { playClick } = useTactileAudio();
  const [selectedCategory, setSelectedCategory] = useState<HelpCategory>('dashboard');
  const triggerElementRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      triggerElementRef.current = document.activeElement as HTMLElement | null;
      if (activeTab === 'giveaways') setSelectedCategory('giveaways');
      else if (activeTab === 'shelf') setSelectedCategory('shelf');
      else if (activeTab === 'steamidle') setSelectedCategory('steamidle');
      else if (activeTab === 'dimmer') setSelectedCategory('dimmer');
      else if (activeTab === 'settings') setSelectedCategory('settings');
      else setSelectedCategory('dashboard');
    } else if (triggerElementRef.current) {
      triggerElementRef.current?.focus?.();
      triggerElementRef.current = null;
    }
  }, [isOpen, activeTab]);

  useEffect(() => {
    return () => {
      triggerElementRef.current?.focus?.();
    };
  }, []);

  const handleClose = () => {
    playClick();
    onClose();
    triggerElementRef.current?.focus?.();
  };

  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(isOpen, dialogRef, handleClose);

  if (!isOpen) return null;

  return (
    <div 
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md flex items-center justify-center p-3 animate-in fade-in duration-150"
      onClick={() => {
        onClose();
        triggerElementRef.current?.focus?.();
      }}
    >
      <div 
        className="w-[min(920px,92vw)] outline-none bg-(--bg-chassis-base) border border-(--border-subtle) rounded-2xl shadow-2xl flex flex-col max-h-[90vh] my-auto overflow-hidden animate-in zoom-in-95 duration-150 relative"
        onClick={(e) => e.stopPropagation()}
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="help-title"
        tabIndex={-1}
      >
        {/* Modal Header - shrink-0 ensures it stays intact */}
        <div className="py-4 px-6 border-b border-(--border-subtle) bg-(--bg-row) flex items-center justify-between gap-4 shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-(--led-mint)/20 border border-(--led-mint)/40 text-(--led-mint) flex items-center justify-center shrink-0 shadow-sm">
              <CircleHelp size={18} aria-hidden="true" focusable="false" />
            </div>
            <div>
              <h2 id="help-title" className="text-sm md:text-base font-bold text-(--text-primary)">
                Справка и горячие клавиши
              </h2>
              <p className="text-[length:var(--fs-xs)] text-[var(--text-muted)] mt-0.5">
                Практические советы, правила работы и быстрые сочетания клавиш
              </p>
            </div>
          </div>

          <button
            onClick={handleClose}
            aria-label="Закрыть"
            className="p-1.5 rounded-lg bg-(--bg-row) hover:bg-(--bg-row-hover) text-[var(--text-muted)] hover:text-(--text-primary) transition-all cursor-pointer active:scale-95 border border-(--border-subtle)"
          >
            <X size={16} aria-hidden="true" focusable="false" />
          </button>
        </div>

        {/* Categories Tab Navigation Strip - shrink-0 */}
        <div className="py-2 px-6 bg-(--bg-chassis-base) border-b border-(--border-subtle) flex flex-wrap items-center gap-1.5 shrink-0">
          {(Object.keys(TAB_TIPS) as Array<Exclude<HelpCategory, 'hotkeys'>>).map((catKey) => {
            const cat = TAB_TIPS[catKey];
            const isCurrentActiveTab = activeTab === catKey;
            const isSelected = selectedCategory === catKey;

            return (
              <button
                key={catKey}
                onClick={() => {
                  playClick();
                  setSelectedCategory(catKey);
                }}
                className={`px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all cursor-pointer shrink-0 select-none ${
                  isSelected
                    ? 'bg-(--led-mint)/25 text-(--led-mint) border border-(--led-mint)/40 shadow-sm'
                    : 'text-[var(--text-muted)] hover:text-(--text-primary) hover:bg-(--bg-row-hover) border border-transparent'
                }`}
              >
                <span>{cat.icon}</span>
                <span>{cat.label}</span>
                {isCurrentActiveTab && (
                  <span className="w-1.5 h-1.5 rounded-full bg-(--led-mint) animate-pulse" title="Текущая открытая вкладка" />
                )}
              </button>
            );
          })}

          <button
            onClick={() => {
              playClick();
              setSelectedCategory('hotkeys');
            }}
            className={`px-2.5 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all cursor-pointer shrink-0 select-none ${
              selectedCategory === 'hotkeys'
                ? 'bg-(--led-mint)/25 text-(--led-mint) border border-(--led-mint)/40 shadow-sm'
                : 'text-[var(--text-muted)] hover:text-(--text-primary) hover:bg-(--bg-row-hover) border border-transparent'
            }`}
          >
            <Keyboard size={15} aria-hidden="true" focusable="false" />
            <span>Клавиши</span>
          </button>
        </div>

        {/* Modal Scrollable Body - flex-1 min-h-0 ensures smooth scrolling without pushing footer offscreen */}
        <div className="py-4 px-6 overflow-y-auto space-y-3 scrollbar-thin flex-1 min-h-0">
          {selectedCategory !== 'hotkeys' ? (
            <>
              <div className="flex items-center justify-between pb-0.5">
                <span className="text-[length:var(--fs-xs)] font-bold text-[var(--text-muted)] uppercase tracking-[0.04em] tabular">
                  {TAB_TIPS[selectedCategory].title}
                </span>
                {activeTab === selectedCategory && (
                  <span className="text-[length:var(--fs-xs)] font-semibold text-(--led-mint) flex items-center gap-1">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                    Активная вкладка
                  </span>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {TAB_TIPS[selectedCategory].tips.map((tip, idx) => (
                  <div
                    key={idx}
                    className="p-3.5 rounded-xl bg-(--bg-row) border border-(--border-subtle) hover:border-(--led-mint)/35 transition-all flex flex-col justify-between gap-2 min-w-0"
                  >
                    <div className="flex items-start justify-between gap-2 min-w-0">
                      <div className="flex items-start gap-2 min-w-0">
                        <div className="p-1 rounded-lg bg-(--bg-well) border border-(--border-subtle) shrink-0 text-(--led-mint)">
                          {tip.icon}
                        </div>
                        <span className="text-xs font-bold text-(--text-primary) leading-snug min-w-0 break-words" title={tip.title}>
                          {tip.title}
                        </span>
                      </div>
                      {tip.badge && (
                        <span className="text-[length:var(--fs-xs)] tabular px-1.5 py-0.5 rounded bg-(--led-mint)/20 text-(--led-mint) border border-(--led-mint)/30 font-semibold shrink-0">
                          {tip.badge}
                        </span>
                      )}
                    </div>
                    <p className="text-[length:var(--fs-xs)] text-[var(--text-muted)] leading-relaxed pl-8">
                      {tip.description}
                    </p>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              <div className="flex items-center justify-between pb-0.5">
                <span className="text-[length:var(--fs-xs)] font-bold text-[var(--text-muted)] uppercase tracking-[0.04em] tabular">
                  Быстрые клавиши и управление
                </span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {HOTKEYS_LIST.filter((hk) => dimmerEnabled || !hk.dimmerOnly).map((hk, idx) => (
                  <div
                    key={idx}
                    className="p-2.5 px-3 rounded-xl bg-(--bg-row) border border-(--border-subtle) flex items-center justify-between gap-2 min-w-0"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-bold text-(--text-primary) leading-snug break-words">{hk.label}</div>
                      <div className="text-[length:var(--fs-xs)] text-[var(--text-muted)] mt-0.5 leading-snug break-words">{!dimmerEnabled && hk.descWithoutDimmer ? hk.descWithoutDimmer : hk.desc}</div>
                    </div>
                    <kbd className="px-2 py-0.5 rounded-md bg-(--bg-well) border border-(--border-subtle) text-[length:var(--fs-xs)] tabular font-bold text-(--led-mint) shadow-inner shrink-0 select-none">
                      {hk.digits && digitRange ? digitRange : hk.key}
                    </kbd>
                  </div>
                ))}
              </div>
            </>
          )}

          {/* Bottom Security / Architecture Note - Compact */}
          <div className="mt-2 p-3 px-4 rounded-xl bg-gradient-to-r from-(--bg-row) to-(--bg-chassis-base) border border-(--led-mint)/30 flex items-start gap-2.5 shrink-0">
            <ShieldCheck size={16} className="text-(--led-mint) shrink-0 mt-0.5" aria-hidden="true" focusable="false" />
            <div className="text-[length:var(--fs-xs)] text-[var(--text-muted)] leading-relaxed">
              <strong className="text-(--text-primary) inline mr-1">Принцип автономности и безопасности Hell Harvest:</strong>
              Пароли, сессии и токены хранятся только в локальных файлах на вашем компьютере. Аналитики и облачных баз нет: данные идут лишь в сервисы, которыми вы пользуетесь (Twitch, GitHub для обновлений, магазины, Steam), а в Telegram или Discord только если вы их подключили.
            </div>
          </div>
        </div>

        {/* Modal Footer - shrink-0 ensures it is ALWAYS 100% visible */}
        <div className="py-3 px-6 border-t border-(--border-subtle) bg-(--bg-row) flex items-center justify-between gap-4 shrink-0">
          <div className="text-[length:var(--fs-xs)] text-[var(--text-muted)] flex items-center gap-1.5">
            <kbd className="px-1.5 py-0.5 rounded bg-(--bg-well) border border-(--border-subtle) text-[length:var(--fs-xs)] tabular text-(--text-primary)">Esc</kbd>
            <span>для закрытия</span>
          </div>

          <a
            href={GUIDE_URL[getLang()]}
            target="_blank"
            rel="noopener noreferrer"
            className="ml-auto px-3 py-1.5 rounded-xl bg-(--bg-well) hover:bg-(--bg-row-hover) border border-(--border-subtle) text-(--text-primary) text-xs font-semibold transition-all cursor-pointer flex items-center gap-1.5 shrink-0 whitespace-nowrap"
          >
            <BookOpen size={13} aria-hidden="true" focusable="false" />
            <span>Подробная инструкция</span>
            <ExternalLink size={12} aria-hidden="true" focusable="false" />
          </a>

          <button
            onClick={handleClose}
            className="px-4 py-1.5 rounded-xl bg-(--led-mint) hover:brightness-110 text-(--cta-text) text-xs font-bold transition-all active:scale-95 cursor-pointer flex items-center gap-1.5 shadow-md shrink-0 whitespace-nowrap"
          >
            <Check size={13} aria-hidden="true" focusable="false" />
            <span>Всё понятно</span>
          </button>
        </div>
      </div>
    </div>
  );
};
